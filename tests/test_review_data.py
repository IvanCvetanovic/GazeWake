"""Regression tests for the findings of the first independent review that concern the data layer (neon.py, session.py, urbanheat.py, timeutil.py,
zipmember.py, mp4probe.py): D2 D3 D4 D5 D6 D7 D8 D9 D12 D14 D16, SEC-03 SEC-04 SEC-08 SEC-09 SEC-10. Each finding has tests that FAIL on the first version of the
code (the ones that would hang or eat memory there say so in a comment) and pass now; a few tests are guards that pin behaviour that must NOT change (a
normal export says nothing, a difference of 1 ms changes nothing, numbers in table.csv stay numbers). Synthetic data only.
Run:  python -I -B -X utf8 tests/test_review_data.py"""
import csv
import hashlib
import io
import json
import math
import os
import shutil
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import contract  # noqa: E402
import fixtures  # noqa: E402
import synthetic  # noqa: E402
from gazewake import annotations, mp4probe, neon, session as sess, timeutil, urbanheat as uh, zipmember  # noqa: E402
from gazewake.session import Session  # noqa: E402

NS = 1_000_000_000
_S = {}
EYE_ROW = "s,r,{ts},3.0,3.1" + "," * 18             # a row of 3d_eye_states.csv with a made-up time stamp and pupil sizes
GAZE_ROW = "s,r,{ts},10.5,20.5,,,,,1,,,,"            # a row of gaze.csv


def setUpModule():
    tmp = tempfile.TemporaryDirectory(prefix="gw review ü ")
    d = Path(tmp.name)
    export = synthetic.build_export_zip(d / "export.zip", seconds=120, deflate=False)
    db_info = synthetic.build_urban_heat_db(d / "urban heat.sqlite", export=export)
    _S.update(tmp=tmp, dir=d, export=export, db_info=db_info, zip=d / "export.zip", db=d / "urban heat.sqlite",
              full=Session.open(d / "export.zip", db_path=d / "urban heat.sqlite"), none=Session.open(d / "export.zip"))


def tearDownModule():
    _S["tmp"].cleanup()


def jsonable(x):
    return json.loads(json.dumps(x, allow_nan=False))


def finishes_within(seconds, fn, *args):
    """fn(*args) in a helper thread: a result, the exception it raised, or an AssertionError when it does not finish (so a regression cannot hang the run)."""
    box = {}

    def run():
        try:
            box["value"] = fn(*args)
        except BaseException as e:                                       # noqa: BLE001 - handed to the caller
            box["error"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise AssertionError(f"did not finish within {seconds} s")
    if "error" in box:
        raise box["error"]
    return box["value"]


def listing(folder: Path) -> dict:
    """Every file in the folder with its size and modification time: a program that writes anything there changes this."""
    return {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(folder.iterdir())}


def edit_db(path, *statements, params=()):
    con = sqlite3.connect(path)
    try:
        for sql in statements:
            con.execute(sql, params) if "?" in sql else con.execute(sql)
        con.commit()
    finally:
        con.close()


def parse_table(data: bytes):
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))


class Base(unittest.TestCase):
    @property
    def dir(self):
        return _S["dir"]

    @property
    def export(self):
        return _S["export"]

    def db_variant(self, name, *statements, **kw):
        p = self.dir / name
        shutil.copy(_S["db"], p)
        edit_db(p, *statements, **kw)
        return p

    def check_contract(self, s: Session):
        d = jsonable(s.describe())
        contract.assert_ok(contract.check_session(d))
        contract.assert_ok(contract.check_world(jsonable(s.world_json())))
        contract.assert_ok(contract.check_tracks(jsonable(s.tracks_json()), d))
        contract.assert_ok(contract.check_lanes(jsonable(s.lanes_json()), d))
        contract.assert_ok(contract.check_route(jsonable(s.route_json()), d))
        return d


# =====================================================================================================================
# D2 - info.json start_time against the first video frame
# =====================================================================================================================
class StartTimeAgainstFirstFrame(Base):
    def build(self, name, delta_ms: float, seconds=30):
        p = self.dir / name
        info = synthetic.build_export_zip(p, seconds=seconds, deflate=False, info_overrides={"start_time": synthetic.START_NS + round(delta_ms * 1e6)})
        return p, info

    def test_t0_is_the_first_frame_when_info_json_is_more_than_a_millisecond_away(self):
        for delta_ms in (1500, -1500, 40):
            p, info = self.build(f"shift{delta_ms}.zip", delta_ms)
            n = neon.NeonExport(str(p))
            self.assertEqual(n.start_ns, info["start_ns"], delta_ms)
            self.assertEqual(n.world_offsets_ns()[0], 0, delta_ms)
            self.assertEqual(n.duration_ns, info["duration_ns"], "the length is the one of info.json")
            notes = [w for w in n.warnings if "first video frame" in w]
            self.assertEqual(len(notes), 1, (delta_ms, n.warnings))
            self.assertIn(f"{abs(delta_ms)} ms", notes[0])
            self.assertIn("later" if delta_ms > 0 else "earlier", notes[0])

    def test_the_session_shows_everything_relative_to_the_first_frame_and_says_so(self):
        p, info = self.build("shift_session.zip", 1500)
        s = Session.open(p)
        d = self.check_contract(s)
        self.assertEqual(d["t0_ns"], str(info["start_ns"]))
        self.assertEqual(s.world_json()["start_ns"], str(info["start_ns"]))
        self.assertEqual(s.world_json()["offsets_ns"][0], 0)
        self.assertEqual(d["gaze"]["first_ms"], (info["gaze_ns"][0] - info["start_ns"]) / 1e6)
        self.assertEqual(list(s.neon.intervals("fixations").t0_ms)[:3], [(f["start_ns"] - info["start_ns"]) / 1e6 for f in info["fixations"][:3]])
        self.assertTrue(any("first video frame" in n for n in d["notes"]), d["notes"])

    def test_a_difference_of_one_millisecond_or_less_changes_nothing(self):
        for delta_ms in (0.5, 1.0, -1.0):
            p, info = self.build(f"tiny{delta_ms}.zip", delta_ms, seconds=10)
            n = neon.NeonExport(str(p))
            self.assertEqual(n.start_ns, synthetic.START_NS + round(delta_ms * 1e6))
            self.assertEqual(n.warnings, [])

    def test_an_unreadable_first_frame_time_does_not_stop_the_export_from_opening(self):
        p = self.dir / "firstbad.zip"
        text = synthetic.read_member(_S["zip"], "world_timestamps.csv").decode("utf-8").splitlines()
        text[1] = text[1].rsplit(",", 1)[0] + ",oops"
        synthetic.replace_member(_S["zip"], p, "world_timestamps.csv", ("\n".join(text) + "\n").encode("utf-8"))
        n = neon.NeonExport(str(p))
        self.assertEqual(n.start_ns, self.export["start_ns"])
        self.assertGreater(len(n.world_offsets_ns()), 100)
        self.assertTrue(any("1 row of the frame time table could not be read" in w for w in n.warnings), n.warnings)


# =====================================================================================================================
# D3 - alignment sentences follow the resolution of the data
# =====================================================================================================================
class AlignmentFollowsResolution(Base):
    def setUp(self):
        self.s = _S["full"]
        self.by = {t.id: t for t in self.s.tracks}

    def test_a_per_minute_column_never_claims_one_second_or_exact(self):
        per_minute = [t for t in self.s.tracks if t.dt_ms == 60000.0]
        self.assertGreater(len(per_minute), 25)
        for t in per_minute:
            self.assertNotIn("about 1 second", t.align, t.id)
            self.assertNotIn("exact", t.align, t.id)
            self.assertIn("minute", t.align, t.id)
        for column in ("gps_speed_ms", "gps_dist_m", "gps_n_fix", "gps_hacc_m"):
            self.assertEqual(self.by[column].align, sess.ALIGN_GPS_MINUTE, column)
        for column in ("neon_n_seconds", "neon_pupil_left_mm", "neon_pupil_right_mm", "neon_n_blinks"):
            self.assertEqual(self.by[column].align, sess.ALIGN_EYE_MINUTE, column)

    def test_the_one_second_route_speed_and_the_eye_tracker_samples_keep_their_sentences_but_the_phone_clock_is_hedged(self):
        self.assertEqual(self.by["gps_speed_1hz"].align, sess.ALIGN_GPS)
        self.assertIn("if the phone clock is right (not measured)", sess.ALIGN_GPS)
        self.assertEqual(self.by["gaze_pupil_left_mm"].align, sess.ALIGN_EYE)
        self.assertEqual(sess.ALIGN_EYE, "exact (one clock)")

    def test_weather_columns_say_every_ten_minutes_and_up_to_ten_minutes_old(self):
        for column in ("ref_tl_c", "ref_tl_flag", "ref_long_label"):
            a = self.by[column].align
            self.assertIn("every 10 minutes", a, column)
            self.assertIn("up to 10 minutes old", a, column)
            self.assertIn("inferred", a, column)
            self.assertNotIn("aligned to about one minute", a, column)
        self.assertIn("10-minute mean that contains the minute", self.by["ref_cglo_wm2"].align, "follows the data dictionary text")
        self.assertIn("every 10 minutes", self.by["ref_cglo_wm2"].align)

    def test_wristband_and_air_sensor_sentences_are_unchanged(self):
        self.assertEqual(self.by["emp_hr_bpm"].align, "one value per minute; aligned to about one minute (inferred)")
        self.assertEqual(self.by["atmo_temp_c"].align, "logged in Vienna time, aligned to about one minute (inferred); needs time to settle to the outside temperature")
        self.assertEqual(self.by["quality_index"].align, sess.ALIGN_UNKNOWN)

    def test_every_sentence_that_was_not_measured_is_hedged(self):
        for t in self.s.tracks:
            if t.align not in (sess.ALIGN_EYE, sess.ALIGN_UNKNOWN):
                self.assertTrue("inferred" in t.align or "not measured" in t.align, (t.id, t.align))

    def test_the_notes_separate_the_sources_and_name_the_summaries(self):
        notes = " ".join(self.s.notes)
        self.assertIn("Weather station: the station reports every 10 minutes, so a value can be up to 10 minutes old (inferred).", notes)
        self.assertIn("Wristband: one value per minute; aligned to about one minute (inferred).", notes)
        self.assertNotIn("Wristband and weather station", notes)
        self.assertIn("Phone GPS (route and speed): about 1 second if the phone clock is right (not measured).", notes)
        self.assertIn("Phone GPS and eye tracker columns from the database are one value per minute (a 60-second summary)", notes)
        self.assertEqual(self.s.describe()["notes"], self.s.notes)

    def test_without_a_route_the_phone_gps_sentence_is_about_the_summaries_only(self):
        no_route = self.db_variant("noroute.sqlite", "DELETE FROM gps_fix")
        s = Session.open(_S["zip"], db_path=no_route)
        notes = " ".join(s.notes)
        self.assertNotIn("about 1 second", notes)
        self.assertIn("Phone GPS and eye tracker columns from the database are one value per minute", notes)

    def test_the_align_function_follows_source_and_resolution(self):
        for source in ("phone GPS", "eye tracker"):
            self.assertNotEqual(sess._align_for(source, 60000.0), sess._align_for(source, None))
            self.assertNotIn("about 1 second", sess._align_for(source, 60000.0))
        self.assertEqual(sess._source_of("gps_dist_m"), ("phone GPS", sess.ALIGN_GPS_MINUTE))
        self.assertEqual(sess._source_of("ref_x", 60000.0, "the 10-MINUTE MEAN of x"), ("weather station", sess.ALIGN_WEATHER_MEAN))
        self.assertEqual(sess._source_of("something_else"), ("database", sess.ALIGN_UNKNOWN))


# =====================================================================================================================
# D4 / SEC-10 - sizes and ranges taken from the export are not trusted
# =====================================================================================================================
class StrayTimeStamps(Base):
    def expected_pupil_length(self):
        return len(neon.NeonExport(str(_S["zip"])).pupil()[0])

    def with_row(self, name, base, row):
        p = self.dir / name
        synthetic.append_rows(_S["zip"], p, base, [row])
        return p

    def test_one_eye_state_row_a_day_away_cannot_create_hundreds_of_thousands_of_bins(self):
        for name, ts in (("later", self.export["start_ns"] + 86400 * NS), ("earlier", self.export["start_ns"] - 3 * 86400 * NS)):
            n = neon.NeonExport(str(self.with_row(f"stray_eye_{name}.zip", "3d_eye_states.csv", EYE_ROW.format(ts=ts))))
            t, left, right = finishes_within(30, n.pupil)
            self.assertEqual(len(t), self.expected_pupil_length(), name)
            self.assertEqual((len(left), len(right)), (len(t), len(t)))
            self.assertTrue(any("1 row of the eye state table lies far outside the recording" in w and "was ignored" in w for w in n.warnings), (name, n.warnings))

    def test_an_eye_state_row_at_time_zero_does_not_freeze_the_session(self):
        # on the first version this made Session.open run for hours and fill the memory (about 1.8e10 bins)
        p = self.with_row("stray_eye_zero.zip", "3d_eye_states.csv", EYE_ROW.format(ts=0))
        s = finishes_within(60, Session.open, p)
        self.assertTrue(any("far outside the recording" in n for n in s.notes), s.notes)
        self.assertEqual(len(s.tracks[0].t_ms), self.expected_pupil_length())
        self.check_contract(s)

    def test_gaze_rows_far_outside_the_recording_are_ignored_and_counted(self):
        base = neon.NeonExport(str(_S["zip"])).gaze()
        far = [GAZE_ROW.format(ts=self.export["start_ns"] + 3 * 86400 * NS), GAZE_ROW.format(ts=0)]
        p = self.dir / "stray_gaze.zip"
        synthetic.append_rows(_S["zip"], p, "gaze.csv", far)
        n = neon.NeonExport(str(p))
        g = n.gaze()
        self.assertEqual(list(g.t_ms), list(base.t_ms))
        self.assertTrue(any("2 rows of the gaze table lie far outside the recording" in w and "were ignored" in w for w in n.warnings), n.warnings)
        s = Session.open(p)
        self.assertEqual(s.describe()["gaze"]["last_ms"], base.t_ms[-1])
        self.assertTrue(any("far outside the recording" in note for note in s.notes))

    def test_rows_just_outside_the_recording_are_still_kept(self):
        p = self.dir / "near_gaze.zip"
        synthetic.append_rows(_S["zip"], p, "gaze.csv", [GAZE_ROW.format(ts=self.export["start_ns"] - 5 * NS)])
        n = neon.NeonExport(str(p))
        self.assertEqual(n.gaze().t_ms[0], -5000.0)
        self.assertFalse([w for w in n.warnings if "far outside" in w], n.warnings)

    def test_all_gaze_rows_outside_gives_a_plain_message(self):
        body = ",".join(synthetic.GAZE_HEADER) + "\n" + "".join(GAZE_ROW.format(ts=self.export["start_ns"] + 5 * 86400 * NS + i) + "\n" for i in range(3))
        p = self.dir / "all_gaze_far.zip"
        synthetic.replace_member(_S["zip"], p, "gaze.csv", body.encode("utf-8"))
        with self.assertRaises(neon.NeonError) as cm:
            Session.open(p)
        self.assertIn("lie far outside the recording", str(cm.exception))


class CorruptLengths(Base):
    def frame_based_duration(self, info):
        f = info["frame_ns"]
        return (f[-1] - info["start_ns"]) + (f[-1] - f[-2])

    def check(self, name, duration):
        p = self.dir / f"{name}.zip"
        info = synthetic.build_export_zip(p, seconds=60, deflate=False, info_overrides={"duration": duration})
        s = finishes_within(60, Session.open, p)
        self.assertEqual(s.neon.duration_ns, self.frame_based_duration(info))
        self.assertTrue(any("more than 24 hours" in n and "length of the video was used instead" in n for n in s.notes), s.notes)
        rows = parse_table(finishes_within(30, s.table_csv, []))
        self.assertLessEqual(len(rows) - 1, 3)
        self.check_contract(s)
        return s

    def test_a_duration_of_two_hundred_days_does_not_make_the_table_enormous(self):
        # on the first version: 333,335 rows of table.csv (16 MB, 6 s) for 2e16 ns
        self.check("duration_two_hundred_days", 2 * 10 ** 16)

    def test_a_duration_beyond_any_number_is_handled_too(self):
        # on the first version: about 1.9e8 minute rows built in a set
        self.check("duration_huge", 10 ** 19)

    def test_a_frame_table_that_reaches_days_into_the_future_is_refused_politely(self):
        p = self.dir / "worldfuture.zip"
        synthetic.append_rows(_S["zip"], p, "world_timestamps.csv", [f"s,r,{self.export['start_ns'] + 10 ** 15}"])
        with self.assertRaises(neon.NeonError) as cm:
            Session.open(p)
        self.assertIn("more than 24 hours", str(cm.exception))
        no_duration = self.dir / "worldfuture2.zip"
        synthetic.append_rows(_S["zip"], no_duration, "world_timestamps.csv", [f"s,r,{self.export['start_ns'] + 10 ** 15}"])
        with self.assertRaises(neon.NeonError):
            neon.NeonExport(str(synthetic_without_duration(no_duration, self.dir / "worldfuture3.zip")))


def synthetic_without_duration(src, dst):
    info = json.loads(synthetic.read_member(src, "info.json"))
    del info["duration"]
    synthetic.replace_member(src, dst, "info.json", json.dumps(info).encode("utf-8"))
    return dst


class ZipSizesAreNotTrusted(Base):
    def test_a_small_zip_with_a_huge_info_json_is_refused_quickly(self):
        deflated = self.dir / "deflated.zip"
        synthetic.build_export_zip(deflated, seconds=10)                                       # the real layout: every table deflated
        info = synthetic.read_member(deflated, "info.json")
        p = self.dir / "bigjson.zip"
        synthetic.replace_member(deflated, p, "info.json", info + b" " * 3_000_000)           # valid JSON, compresses to a few kB
        self.assertLess(p.stat().st_size, 1_000_000, "the zip is much smaller than what its info.json unpacks to")
        t = time.perf_counter()
        with self.assertRaises(neon.NeonError) as cm:
            neon.NeonExport(str(p))
        self.assertLess(time.perf_counter() - t, 5)
        self.assertIn("info.json", str(cm.exception))
        self.assertIn("far larger", str(cm.exception))
        self.assertNotIn(str(self.dir), str(cm.exception))

    def test_a_table_whose_declared_size_is_beyond_the_limit_is_refused_politely(self):
        with mock.patch.dict(neon._BYTE_LIMITS, {"gaze.csv": 1000}):
            with self.assertRaises(neon.NeonError) as cm:
                neon.NeonExport(str(_S["zip"]))
        self.assertIn("gaze.csv", str(cm.exception))
        self.assertIn("far larger than any recording", str(cm.exception))
        with mock.patch.object(neon, "MAX_TABLE_BYTES", 100):
            with self.assertRaises(neon.NeonError) as cm:
                neon.NeonExport(str(_S["zip"]))
        self.assertIn("far larger than any recording", str(cm.exception))

    def test_a_table_is_read_through_a_limited_reader_whatever_the_zip_says(self):
        n = neon.NeonExport(str(_S["zip"]))                                            # opens fine with the real limits ...
        with mock.patch.dict(neon._BYTE_LIMITS, {"gaze.csv": 5000}):                   # ... but the bytes that really arrive are counted
            with self.assertRaises(neon.NeonError) as cm:
                n.gaze()
        self.assertIn("far larger than any recording", str(cm.exception))
        limited = neon._SizeLimited(io.BytesIO(b"a,b\n" * 1000), 100, "gaze.csv")
        with self.assertRaises(neon.NeonError):
            list(csv.reader(io.TextIOWrapper(limited, encoding="utf-8-sig", newline="")))
        self.assertEqual(neon._SizeLimited(io.BytesIO(b"x" * 50), 50, "gaze.csv").read(), b"x" * 50)
        with self.assertRaises(neon.NeonError):
            neon._SizeLimited(io.BytesIO(b"x" * 51), 50, "gaze.csv").read()

    def test_a_table_with_far_too_many_rows_is_refused_politely(self):
        n = neon.NeonExport(str(_S["zip"]))
        with mock.patch.object(neon, "MAX_SAMPLE_ROWS", 50):
            with self.assertRaises(neon.NeonError) as cm:
                n.gaze()
            self.assertIn("far more rows", str(cm.exception))
            with self.assertRaises(neon.NeonError):
                n.pupil()
        with mock.patch.object(neon, "MAX_TABLE_ROWS", 1):
            with self.assertRaises(neon.NeonError):
                n.world_offsets_ns()
            with self.assertRaises(neon.NeonError):
                n.intervals("fixations")
            with self.assertRaises(neon.NeonError):
                n.events()
        self.assertGreater(len(n.gaze().t_ms), 50, "nothing was remembered from the failed parses")

    def test_an_optional_table_over_the_row_limit_becomes_a_note_not_a_failure(self):
        p = self.dir / "manyblinks.zip"
        start = self.export["start_ns"]
        synthetic.append_rows(_S["zip"], p, "blinks.csv", [f"s,r,{i + 1000},{start + i},{start + i + 1},0.000001" for i in range(self.export["n_frames"] + 100)])
        with mock.patch.object(neon, "MAX_TABLE_ROWS", self.export["n_frames"] + 50):       # more than the 3600 frames, fewer than the blinks
            s = Session.open(p)
        self.assertTrue(any("blinks could not be read" in n and "far more rows" in n for n in s.notes), s.notes)
        self.assertNotIn("blinks", [ln.id for ln in s.lanes])

    def test_the_limits_are_generous_for_a_four_hour_recording(self):
        hours = 4
        gaze_rows = hours * 3600 * 200
        self.assertLessEqual(gaze_rows * 6, neon.MAX_SAMPLE_ROWS)
        self.assertLessEqual(gaze_rows * 400 * 5, neon.MAX_SAMPLE_BYTES)                 # 400 bytes per row is more than a wide eye-state row has
        frames = hours * 3600 * 60
        self.assertLessEqual(frames * 6, neon.MAX_TABLE_ROWS)                            # frames at 60 fps; fixations, saccades and blinks are far fewer
        self.assertLessEqual(frames * 100 * 10, neon.MAX_TABLE_BYTES)                    # 100 bytes per frame row
        self.assertLessEqual(hours * 3600 * 10 * 30, neon.MAX_PUPIL_STEPS)               # pupil steps of 100 ms
        self.assertLessEqual(hours * 3600 * neon._NS * 6, neon.MAX_DURATION_NS)
        self.assertGreater(neon.MAX_INFO_BYTES, 100 * 2_500)                              # a real info.json is about 2.5 kB
        self.assertGreater(neon.OUTSIDE_MARGIN_NS, 30 * neon._NS)

    def test_a_pupil_step_that_would_make_millions_of_bins_is_refused(self):
        n = neon.NeonExport(str(_S["zip"]))
        with mock.patch.object(neon, "MAX_PUPIL_STEPS", 100):
            with self.assertRaises(neon.NeonError) as cm:
                n.pupil(100.0)
        self.assertIn("five million steps", str(cm.exception))

    def test_a_member_that_claims_more_bytes_than_the_zip_file_has(self):
        p = self.dir / "claims.zip"
        fixtures.build_zip(p, [("clip.mp4", b"x" * 1000, b"", b"")])
        data = bytearray(p.read_bytes())
        at = data.find(b"PK\x01\x02")
        struct.pack_into("<II", data, at + 20, 5_000_000, 5_000_000)                    # compressed and uncompressed size of the central directory entry
        q = self.dir / "claims2.zip"
        q.write_bytes(bytes(data))
        with self.assertRaises(zipmember.NotStreamable):
            zipmember.locate_stored(str(q), "clip.mp4")
        struct.pack_into("<II", data, at + 20, 1000, 999)
        q.write_bytes(bytes(data))
        with self.assertRaises(zipmember.NotStreamable):
            zipmember.locate_stored(str(q), "clip.mp4")
        self.assertEqual(zipmember.locate_stored(str(p), "clip.mp4").size, 1000)

    def test_an_export_whose_video_claims_more_than_the_file_has_is_called_damaged(self):
        p = self.dir / "videoclaims.zip"
        shutil.copy(_S["zip"], p)
        data = bytearray(p.read_bytes())
        name = (self.export["folder"] + self.export["video_name"]).encode("utf-8")
        at = 0
        while True:
            at = data.find(b"PK\x01\x02", at + 1)
            n = struct.unpack_from("<H", data, at + 28)[0]
            if bytes(data[at + 46:at + 46 + n]) == name:
                break
        size = struct.unpack_from("<I", data, at + 24)[0]
        struct.pack_into("<II", data, at + 20, size + 1_000_000_000, size + 1_000_000_000)        # (the zip is a few MB: 1 GB more is beyond its end)
        p.write_bytes(bytes(data))
        with self.assertRaises(neon.NeonError) as cm:
            neon.NeonExport(str(p))
        self.assertIn("damaged or incomplete", str(cm.exception))

    def test_a_video_made_of_millions_of_tiny_boxes_is_refused_by_the_probe_and_the_export_still_opens(self):
        free = struct.pack(">I4s", 8, b"free")
        boxes = free * (mp4probe.MAX_TOP_LEVEL_BOXES + 10)
        reads = []

        def read(off, n):
            reads.append(1)
            return boxes[off:off + n]
        with self.assertRaises(mp4probe.Mp4Error):
            mp4probe.top_level(read, len(boxes))
        self.assertLessEqual(len(reads), mp4probe.MAX_TOP_LEVEL_BOXES + 1)
        p = self.dir / "manyboxes.zip"
        synthetic.build_export_zip(p, seconds=5, deflate=False, video_bytes=free * 600)
        with mock.patch.object(mp4probe, "MAX_TOP_LEVEL_BOXES", 500):                  # (a smaller limit, so that the zip-level check is quick)
            n = neon.NeonExport(str(p))
        self.assertTrue(all(v is None for v in n.video_info.values()))
        small = struct.pack(">I4s", 8, b"free") * 100
        self.assertEqual(len(mp4probe.top_level(lambda off, k: small[off:off + k], len(small))), 100)


# =====================================================================================================================
# D5 / D16 / SEC-08 / SEC-09 - the database
# =====================================================================================================================
class BadCellsInTheDatabase(Base):
    FIRST = "participant_id='P01' AND t_utc=(SELECT MIN(t_utc) FROM gps_fix WHERE participant_id='P01')"

    def test_a_text_or_blank_position_skips_that_fix_and_does_not_stop_the_session(self):
        truth = len(_S["db_info"]["route"])
        for k, bad in enumerate(("", "n/a", b"\x00\x01", 1e30, -91.0)):
            p = self.db_variant(f"badlat{k}.sqlite", f"UPDATE gps_fix SET lat=? WHERE {self.FIRST}", params=(bad,))
            s = Session.open(_S["zip"], db_path=p)
            d = self.check_contract(s)
            self.assertEqual(d["route"]["n"], truth - 1, repr(bad))
            self.assertGreater(len(d["tracks"]), 25, repr(bad))
            self.assertTrue(any("1 GPS fix in the Urban Heat database had no usable position and was skipped" in n for n in d["notes"]), (repr(bad), d["notes"]))
            self.assertEqual(s.route.t_ns[0], _S["db_info"]["route"][1]["t_ns"])
        p = self.db_variant("badlon.sqlite", f"UPDATE gps_fix SET lon='x' WHERE {self.FIRST}")
        self.assertEqual(len(uh.UrbanHeatDb(str(p)).route("P01").t_ns), truth - 1)

    def test_a_value_that_cannot_be_read_never_stops_the_session(self):
        for error in (ValueError("x"), TypeError("x"), OverflowError("x"), sqlite3.DatabaseError("x")):
            with mock.patch.object(uh.UrbanHeatDb, "route", side_effect=error):
                s = Session.open(_S["zip"], db_path=_S["db"])
            self.assertTrue(any("could not be used" in n and "values that GazeWake cannot read" in n for n in s.notes), (error, s.notes))
            self.assertEqual({t.id for t in s.tracks}, {"gaze_pupil_left_mm", "gaze_pupil_right_mm"})
            self.check_contract(s)


class DuplicateRowsAndOwners(Base):
    def test_a_minute_that_appears_twice_keeps_the_first_row_and_says_so(self):
        p = self.db_variant("dup.sqlite", "DROP INDEX idx_analysis_minute")
        con = sqlite3.connect(p)
        try:
            cols = [r[1] for r in con.execute("PRAGMA table_info(analysis_minute)")]
            row = list(con.execute("SELECT * FROM analysis_minute WHERE participant='P01' ORDER BY time_utc LIMIT 1 OFFSET 5").fetchone())
            first_value = row[cols.index("emp_hr_bpm")]
            self.assertNotEqual(first_value, 999.0)
            row[cols.index("emp_hr_bpm")] = 999.0
            con.execute("INSERT INTO analysis_minute VALUES (" + ",".join("?" * len(cols)) + ")", row)
            con.commit()
        finally:
            con.close()
        db = uh.UrbanHeatDb(str(p))
        tracks = {t.column: t for t in db.minute_tracks("P01")}
        t_ns = list(tracks["emp_hr_bpm"].t_ns)
        self.assertTrue(all(b > a for a, b in zip(t_ns, t_ns[1:])), "one point per minute, in time order")
        self.assertEqual(t_ns, _S["db_info"]["minute_ns"])
        self.assertEqual(len(tracks["emp_hr_bpm"].v), len(t_ns))
        self.assertEqual(len(db.warnings), 1)
        self.assertIn("1 row of the Urban Heat database for this recording repeats a minute that is already there and was ignored", db.warnings[0])
        self.assertIn("only one row per minute is shown", db.warnings[0])
        s = Session.open(_S["zip"], db_path=p)
        self.assertTrue(any("repeats a minute" in n for n in s.notes), s.notes)
        hr = next(t for t in s.tracks if t.id == "emp_hr_bpm")
        self.assertEqual(len(hr.t_ms), len(set(hr.t_ms)))
        self.assertIn(hr.v[5], (first_value, 999.0))
        rows = parse_table(s.table_csv([]))
        self.assertEqual(len(rows) - 1, len({r[0] for r in rows[1:]}), "one row per minute in table.csv")

    def test_minutes_in_mixed_time_formats_are_put_in_time_order(self):
        p = self.db_variant("mixedfmt.sqlite")
        third = _S["db_info"]["minute_ns"][3]
        local = timeutil.ns_to_iso(third + 7200 * NS, precision="s")[:-1] + "+02:00"       # the same instant written with an offset: as text it sorts last
        edit_db(p, "UPDATE analysis_minute SET time_utc=? WHERE participant='P01' AND time_utc=?", params=(local, timeutil.ns_to_iso(third, precision="s")))
        t_ns = list(next(t for t in uh.UrbanHeatDb(str(p)).minute_tracks("P01") if t.column == "emp_hr_bpm").t_ns)
        self.assertEqual(t_ns, _S["db_info"]["minute_ns"])

    def test_two_participants_for_one_recording_the_first_by_id_is_used_always_and_it_is_said(self):
        rid = self.export["recording_id"]
        p = self.db_variant("twoowners.sqlite", "DELETE FROM neon_recording WHERE participant_id='P01'")
        edit_db(p, "UPDATE neon_recording SET recording_id=? WHERE participant_id='P02'", params=(rid.upper(),))
        edit_db(p, "INSERT INTO neon_recording (recording_id, participant_id, start_ns, start_utc, end_ns, end_utc) VALUES (?, 'P01', 0, 'x', 0, 'x')", params=(rid,))
        # (the P02 row is the first one in the table, the P01 row the last: the first version took whichever row came first)
        con = sqlite3.connect(p)
        try:
            self.assertEqual([r[0] for r in con.execute("SELECT participant_id FROM neon_recording WHERE lower(recording_id)=lower(?)", (rid,))], ["P02", "P01"])
        finally:
            con.close()
        db = uh.UrbanHeatDb(str(p))
        self.assertEqual(db.participant_for_recording(rid), "P01")
        self.assertEqual(len(db.warnings), 1)
        self.assertIn("lists this recording for 2 participants", db.warnings[0])
        self.assertNotIn("P0", db.warnings[0], "no participant id in a message")
        s = Session.open(_S["zip"], db_path=p)
        self.assertTrue(any("lists this recording for 2 participants" in n for n in s.notes))
        self.assertEqual(db.participant_for_recording(rid.upper()), "P01")

    def test_one_owner_says_nothing(self):
        db = uh.UrbanHeatDb(str(_S["db"]))
        db.participant_for_recording(self.export["recording_id"])
        self.assertEqual(db.warnings, [])
        self.assertFalse([n for n in _S["full"].notes if "repeat" in n or "lists this recording" in n or "WAL" in n])


class WalDatabase(Base):
    def wal_copy(self, name):
        p = self.dir / name
        shutil.copy(_S["db"], p)
        edit_db(p, "PRAGMA journal_mode=WAL")
        return p

    def test_the_detection_reads_the_header_bytes(self):
        p = self.dir / "walbytes.sqlite"
        synthetic.build_urban_heat_db(p, export=self.export, wal=True)
        head = p.read_bytes()[:20]
        self.assertEqual((head[18], head[19]), (2, 2))
        self.assertEqual(uh.UrbanHeatDb(str(p))._wal_state(), "clean")
        self.assertEqual(uh.UrbanHeatDb(str(_S["db"]))._wal_state(), "")

    def test_a_wal_database_is_read_without_creating_any_file_next_to_it(self):
        folder = self.dir / "walfolder"
        folder.mkdir()
        p = folder / "wal.sqlite"
        synthetic.build_urban_heat_db(p, export=self.export, wal=True)
        self.assertEqual(sorted(listing(folder)), ["wal.sqlite"], "a cleanly closed WAL database leaves no -wal / -shm file")
        before, digest = listing(folder), hashlib.sha256(p.read_bytes()).hexdigest()
        s = Session.open(_S["zip"], db_path=p)
        s.table_csv([])
        s.describe()
        db = uh.UrbanHeatDb(str(p))
        db.minute_tracks("P01"), db.route("P01"), db.walk_ns("P01"), db.participant_for_recording(self.export["recording_id"])
        self.assertEqual(listing(folder), before, "no -wal / -shm file, nothing touched")
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), digest)
        self.assertGreater(len(s.tracks), 25, "the data are all there")
        self.assertTrue(any("WAL mode" in n and "without writing anything" in n and "not seen" in n for n in s.notes), s.notes)
        self.check_contract(s)

    def test_a_wal_database_on_a_read_only_folder_attribute_still_opens(self):
        folder = self.dir / "walro"
        folder.mkdir()
        p = folder / "wal.sqlite"
        synthetic.build_urban_heat_db(p, export=self.export, wal=True)
        os.chmod(p, 0o444)                                                      # the read-only attribute of a copied / archived file
        try:
            self.assertGreater(len(uh.UrbanHeatDb(str(p)).minute_tracks("P01")), 25)
            self.assertEqual(sorted(listing(folder)), ["wal.sqlite"])
        finally:
            os.chmod(p, 0o666)

    def test_a_database_with_unsaved_changes_in_its_wal_file_is_refused_with_a_plain_message(self):
        folder = self.dir / "walpending"
        folder.mkdir()
        p = folder / "wal.sqlite"
        synthetic.build_urban_heat_db(p, export=self.export, wal=True)
        writer = sqlite3.connect(p)
        try:
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("UPDATE gps_fix SET hacc_m = hacc_m + 1")
            writer.commit()                                                     # committed, but only in the -wal file
            self.assertGreater((folder / "wal.sqlite-wal").stat().st_size, 0)
            before = listing(folder)
            with self.assertRaises(uh.UrbanHeatError) as cm:
                uh.UrbanHeatDb(str(p))
            self.assertIn("not saved into the file itself yet", str(cm.exception))
            self.assertIn("Close the other program", str(cm.exception))
            self.assertNotIn(str(folder), str(cm.exception))
            s = Session.open(_S["zip"], db_path=p)
            self.assertTrue(any("could not be used" in n and "not saved into the file itself yet" in n for n in s.notes), s.notes)
            self.assertEqual({t.id for t in s.tracks}, {"gaze_pupil_left_mm", "gaze_pupil_right_mm"})
            self.assertEqual(listing(folder), before, "the reader added and changed nothing")
        finally:
            writer.close()


class OnlyRealTablesAndATimeLimit(Base):
    def test_a_view_in_place_of_a_table_is_refused_and_named(self):
        p = self.db_variant("viewed.sqlite", "ALTER TABLE analysis_minute RENAME TO am_real", "CREATE VIEW analysis_minute AS SELECT * FROM am_real")
        with self.assertRaises(uh.UrbanHeatError) as cm:
            uh.UrbanHeatDb(str(p))
        text = str(cm.exception)
        self.assertIn("'analysis_minute'", text)
        self.assertIn("a view, not a real table", text)
        self.assertNotIn(str(self.dir), text)
        s = Session.open(_S["zip"], db_path=p)
        self.assertTrue(any("not a real table" in n or "a view" in n for n in s.notes), s.notes)
        self.assertEqual({t.id for t in s.tracks}, {"gaze_pupil_left_mm", "gaze_pupil_right_mm"})

    def test_a_virtual_table_in_place_of_a_table_is_refused_too(self):
        p = self.db_variant("virtual.sqlite")
        con = sqlite3.connect(p)
        try:
            con.execute("DROP TABLE data_dictionary")
            try:
                con.execute("CREATE VIRTUAL TABLE data_dictionary USING fts5(table_name, column_name, unit, description, rule)")
            except sqlite3.OperationalError:
                self.skipTest("this SQLite has no fts5")
            con.commit()
        finally:
            con.close()
        with self.assertRaises(uh.UrbanHeatError) as cm:
            uh.UrbanHeatDb(str(p))
        self.assertIn("'data_dictionary'", str(cm.exception))
        self.assertIn("not a real table", str(cm.exception))

    def test_real_tables_are_still_fine_and_a_missing_one_is_still_called_missing(self):
        uh.UrbanHeatDb(str(_S["db"]))
        p = self.db_variant("nowalk.sqlite", "DROP TABLE walk")
        with self.assertRaises(uh.UrbanHeatError) as cm:
            uh.UrbanHeatDb(str(p))
        self.assertIn("missing the table 'walk'", str(cm.exception))

    def test_a_query_that_never_ends_is_interrupted_with_a_plain_message(self):
        db = uh.UrbanHeatDb(str(_S["db"]))

        def never_ending():
            with db._db() as con:
                con.execute("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT count(*) FROM c").fetchall()
        with mock.patch.object(uh, "QUERY_TIMEOUT_S", 0.5), mock.patch.object(uh, "PROGRESS_STEPS", 1000):
            t = time.perf_counter()
            with self.assertRaises(uh.UrbanHeatError) as cm:
                finishes_within(30, never_ending)                               # on the first version this never came back
            self.assertLess(time.perf_counter() - t, 10)
        self.assertIn("took too long", str(cm.exception))
        self.assertIn("0.5 seconds", str(cm.exception))
        self.assertNotIn("interrupted", str(cm.exception))

    def test_the_time_limit_is_generous_and_does_not_disturb_normal_calls(self):
        self.assertGreaterEqual(uh.QUERY_TIMEOUT_S, 10)
        db = uh.UrbanHeatDb(str(_S["db"]))
        self.assertGreater(len(db.minute_tracks("P01")), 25)

    def test_row_limits(self):
        db = uh.UrbanHeatDb(str(_S["db"]))
        with mock.patch.object(uh, "MAX_MINUTE_ROWS", 5):
            with self.assertRaises(uh.UrbanHeatError) as cm:
                db.minute_tracks("P01")
        self.assertIn("more than 5 minutes", str(cm.exception))
        with mock.patch.object(uh, "MAX_GPS_ROWS", 5):
            with self.assertRaises(uh.UrbanHeatError) as cm:
                db.route("P01")
        self.assertIn("more than 5 GPS fixes", str(cm.exception))
        s = Session.open(_S["zip"], db_path=_S["db"])
        self.assertGreater(len(s.tracks), 25)


# =====================================================================================================================
# D6 - cross-checks between the tables and the video
# =====================================================================================================================
class CrossChecks(Base):
    def test_an_unreadable_frame_row_says_the_later_frames_may_be_off(self):
        lines = synthetic.read_member(_S["zip"], "world_timestamps.csv").decode("utf-8").splitlines()
        lines[101] = lines[101].rsplit(",", 1)[0] + ",NaN"
        p = self.dir / "worldbad.zip"
        synthetic.replace_member(_S["zip"], p, "world_timestamps.csv", ("\n".join(lines) + "\n").encode("utf-8"))
        s = Session.open(p)
        notes = [n for n in s.notes if "frame time table" in n]
        self.assertEqual(len(notes), 1, s.notes)
        self.assertIn("1 row of the frame time table could not be read and was skipped", notes[0])
        self.assertIn("no longer line up", notes[0])
        self.assertIn("off by a frame", notes[0])

    def test_a_frame_count_that_differs_from_the_table_is_a_warning(self):
        n_rows = self.export["n_frames"]
        for frames in (n_rows + 5, n_rows - 3):
            video = dict(width=None, height=None, fps=None, frames=frames, duration_s=None, index_before_data=None)
            with mock.patch.object(neon.NeonExport, "_probe_video", return_value=video):
                n = neon.NeonExport(str(_S["zip"]))
                n.world_offsets_ns()
            self.assertEqual(len([w for w in n.warnings if "frames" in w]), 1, n.warnings)
            self.assertIn(f"The video has {frames} frames, but the frame time table has {n_rows} rows", n.warnings[0])
        video = dict(width=None, height=None, fps=None, frames=n_rows, duration_s=None, index_before_data=None)
        with mock.patch.object(neon.NeonExport, "_probe_video", return_value=video):
            n = neon.NeonExport(str(_S["zip"]))
            n.world_offsets_ns()
        self.assertEqual(n.warnings, [], "the same count says nothing")

    @unittest.skipUnless(synthetic.test_clip(), "set GAZEWAKE_TEST_CLIP to the synthetic clip to run this")
    def test_a_real_mp4_index_with_five_frames_more_than_the_table(self):
        video, pts = synthetic.test_clip()
        p = self.dir / "clipshort.zip"
        synthetic.build_export_zip(p, video_bytes=video, frame_times_ms=pts[:-5], seconds=3, deflate=False)
        s = Session.open(p)
        self.assertTrue(any(f"The video has {len(pts)} frames, but the frame time table has {len(pts) - 5} rows" in n for n in s.notes), s.notes)
        ok = self.dir / "clipok.zip"
        synthetic.build_export_zip(ok, video_bytes=video)
        self.assertFalse([n for n in Session.open(ok).notes if "frames" in n])

    def test_a_recording_length_that_disagrees_with_the_frames_is_a_warning(self):
        for factor in (0.5, 3):
            p = self.dir / f"len{factor}.zip"
            info = synthetic.build_export_zip(p, seconds=60, deflate=False, info_overrides={"duration": round(60 * NS * factor)})
            s = Session.open(p)
            notes = [n for n in s.notes if "recording length" in n]
            self.assertEqual(len(notes), 1, (factor, s.notes))
            self.assertIn(f"is {60 * factor:.0f} s", notes[0])
            self.assertIn("do not end together", notes[0])
            self.assertEqual(s.neon.duration_ns, round(60 * NS * factor), "the length of info.json is still the one used")
        self.assertFalse([n for n in _S["full"].notes if "recording length" in n])

    def test_nothing_is_said_about_a_normal_export(self):
        self.assertEqual(neon.NeonExport(str(_S["zip"])).warnings, [])
        self.assertEqual([n for n in _S["full"].notes if any(w in n for w in ("frames", "recording length", "first video frame", "far outside", "skipped"))], [])


# =====================================================================================================================
# D7 / SEC-03 - spreadsheet formulas in table.csv
# =====================================================================================================================
class TableCsvFormulaGuard(Base):
    LABELS = ["=1+1", "+SUM(A1)", "-2+3", "- unclear", "@SUM(1)", "\t=cmd", "\r=cmd", "plain", "has = inside", ""]

    def cell_for(self, s, label, at_ms=1000.0):            # (s: a session without a database, whose first row is the first minute of the recording)
        rows = parse_table(s.table_csv([{"label": label, "t0_ms": at_ms, "t1_ms": None}]))
        return rows[1][-1]

    def test_a_label_that_looks_like_a_formula_gets_an_apostrophe_like_annotations_csv(self):
        s = _S["none"]
        for label in self.LABELS:
            if label.strip():
                self.assertEqual(self.cell_for(s, label), annotations._cell(label), repr(label))
        for label in ("=1+1", "+SUM(A1)", "-2+3", "- unclear", "@SUM(1)", "\t=cmd", "\r=cmd"):
            self.assertTrue(self.cell_for(s, label).startswith("'"), repr(label))
        self.assertEqual(self.cell_for(s, "plain"), "plain")
        self.assertEqual(self.cell_for(s, "has = inside"), "has = inside")

    def test_it_is_the_joined_cell_that_is_guarded_and_the_same_as_in_annotations_csv(self):
        s = _S["none"]
        items = [{"label": "=1+1", "t0_ms": 1000.0, "t1_ms": None}, {"label": "+SUM(A1)", "t0_ms": 2000.0, "t1_ms": None}, {"label": "-2+3", "t0_ms": 3000.0, "t1_ms": None}]
        self.assertEqual(parse_table(s.table_csv(items))[1][-1], "'=1+1; +SUM(A1); -2+3")
        # the same labels in annotations.csv
        store = annotations.AnnotationStore(self.dir / "ann_formula", "0123456789abcdef")
        store.replace([{"id": f"a{i}", "lane": "x", "label": it["label"], "t0_ms": it["t0_ms"], "t1_ms": None, "note": "", "created": "2026-01-01T00:00:00Z"}
                       for i, it in enumerate(items)], None)
        rows = parse_table(store.to_csv("UTC", self.export["start_ns"]))
        self.assertEqual([r[1] for r in rows[1:]], ["'=1+1", "'+SUM(A1)", "'-2+3"])

    def test_empty_labels_add_nothing_and_leave_no_stray_separator(self):
        s = _S["none"]
        items = [{"label": "first", "t0_ms": 1000.0, "t1_ms": None}, {"label": "", "t0_ms": 1500.0, "t1_ms": None}, {"label": "  ", "t0_ms": 1600.0, "t1_ms": None},
                 {"label": "last", "t0_ms": 2000.0, "t1_ms": None}]
        self.assertEqual(parse_table(s.table_csv(items))[1][-1], "first; last")
        self.assertEqual(parse_table(s.table_csv([{"label": "", "t0_ms": 1500.0, "t1_ms": None}]))[1][-1], "")
        self.assertEqual(parse_table(s.table_csv([{"label": "=1+1", "t0_ms": 1500.0, "t1_ms": None}, {"label": "", "t0_ms": 1600.0, "t1_ms": None}]))[1][-1], "'=1+1")

    def test_numbers_are_not_touched_a_negative_value_stays_a_number(self):
        s = Session.open(_S["zip"], db_path=_S["db"])
        track = next(t for t in s.tracks if t.id == "emp_hr_bpm")
        track.v[0] = -5.5
        rows = parse_table(s.table_csv([]))
        self.assertEqual(rows[1][rows[0].index("emp_hr_bpm")], "-5.5")
        self.assertEqual(rows[1][0][0], "2")

    def test_a_column_name_that_starts_with_a_minus_is_guarded_in_the_header(self):
        s = Session.open(_S["zip"], db_path=_S["db"])
        base = next(t for t in s.tracks if t.id == "emp_hr_bpm")
        s._add_track("-odd", group="Other", label="x", unit="", kind="step", dt_ms=60000.0, t_ms=base.t_ms, v=base.v, source="database", align="a", description="")
        header = parse_table(s.table_csv([]))[0]
        self.assertIn("'-odd", header)
        self.assertNotIn("-odd", header)
        self.assertEqual(header[:2], ["time_utc", "time_local"])


# =====================================================================================================================
# D8 - a GPS track that misses the recording, and a stray point
# =====================================================================================================================
class GpsTrackAgainstTheRecording(Base):
    def open_gpx(self, name, data):
        g = self.dir / name
        g.write_bytes(data)
        return Session.open(_S["zip"], gpx_path=g)

    def test_a_track_two_hours_late_or_a_day_early_gets_a_note(self):
        for name, shift_ns, pattern in (("late", 2 * 3600 * NS, r"it starts \d+ minutes after the recording ends"),
                                        ("early", -86400 * NS, r"it ends [\d.]+ hours before the recording starts")):
            s = self.open_gpx(f"{name}.gpx", synthetic.build_gpx(start_ns=synthetic.GPX_START_NS + shift_ns, seconds=100))
            notes = [n for n in s.notes if "does not overlap" in n]
            self.assertEqual(len(notes), 1, (name, s.notes))
            self.assertRegex(notes[0], pattern)
            self.assertIn("Check that the GPS data belong to this recording and that their times are UTC", notes[0])
            self.assertEqual(s.describe()["route"], {"n": 101})
            self.check_contract(s)
        self.assertLess(s.walk[1], 0)

    def test_a_track_inside_the_recording_says_nothing(self):
        s = self.open_gpx("inside.gpx", synthetic.build_gpx(start_ns=synthetic.GPX_START_NS, seconds=60))
        self.assertFalse([n for n in s.notes if "overlap" in n or "away from the rest" in n])
        self.assertFalse([n for n in _S["full"].notes if "overlap" in n])

    def test_a_track_longer_than_the_recording_that_reaches_into_it_says_nothing(self):
        s = self.open_gpx("long.gpx", synthetic.build_gpx(start_ns=synthetic.GPX_START_NS - 3600 * NS, seconds=2 * 3600))
        self.assertFalse([n for n in s.notes if "overlap" in n])
        self.assertLess(s.walk[0], 0)

    def test_one_point_stamped_1970_is_left_out_and_does_not_stretch_the_walk(self):
        text = synthetic.build_gpx(start_ns=synthetic.GPX_START_NS, seconds=100).decode("utf-8")
        text = text.replace("<trkseg>\n", '<trkseg>\n      <trkpt lat="1.5" lon="2.5"><ele>400</ele><time>1970-01-01T00:00:00Z</time></trkpt>\n', 1)
        s = self.open_gpx("bogus.gpx", text.encode("utf-8"))
        self.assertEqual(s.describe()["route"], {"n": 101}, "the 101 real points remain")
        start = self.export["start_ns"]
        self.assertEqual(s.walk, ((synthetic.GPX_START_NS - start) / 1e6, (synthetic.GPX_START_NS + 100 * NS - start) / 1e6))
        self.assertTrue(all(t >= 0 for t in s.route_json()["t_ms"]))
        notes = [n for n in s.notes if "away from the rest" in n]
        self.assertEqual(notes, ["1 GPS point lay more than a day away from the rest of the track and was ignored."])
        self.assertFalse([n for n in s.notes if "does not overlap" in n])
        self.check_contract(s)

    def test_a_stray_fix_in_the_database_route_too_and_the_walk_comes_from_the_fixes_that_remain(self):
        p = self.db_variant("strayfix.sqlite", "UPDATE gps_fix SET t_utc='1970-01-01T00:00:00Z' WHERE participant_id='P01' AND t_utc=(SELECT MAX(t_utc) FROM gps_fix WHERE participant_id='P01')")
        s = Session.open(_S["zip"], db_path=p)
        truth = _S["db_info"]["route"]
        self.assertEqual(s.describe()["route"], {"n": len(truth) - 1})
        self.assertEqual(s.walk[1], (truth[-2]["t_ns"] - self.export["start_ns"]) / 1e6)
        self.assertTrue(any("1 GPS point lay more than a day away" in n for n in s.notes))

    def test_stray_fixes_helper_leaves_a_clean_route_alone(self):
        route = sess._route_from_points([sess.gpx.GpsPoint(t_ns=p["t_ns"], lat=p["lat"], lon=p["lon"]) for p in synthetic.gpx_points(seconds=10)])
        same, dropped = sess._drop_far_fixes(route)
        self.assertIs(same, route)
        self.assertEqual(dropped, 0)


# =====================================================================================================================
# D9 / SEC-04 - the annotation key of an export without a recording id
# =====================================================================================================================
class StoreKeySource(Base):
    def without_id(self, name, seed, **kw):
        p = self.dir / name
        info = synthetic.build_export_zip(p, seconds=20, seed=seed, deflate=False, info_overrides={"recording_id": None}, **kw)
        return p, info

    def test_with_a_recording_id_the_source_is_the_id(self):
        n = neon.NeonExport(str(_S["zip"]))
        self.assertEqual(n.recording_id, self.export["recording_id"])
        self.assertEqual(n.store_key_source, self.export["recording_id"])
        self.assertFalse([w for w in n.warnings if "recording id" in w])

    def test_without_a_recording_id_the_source_is_a_fingerprint_of_the_file(self):
        a, _ = self.without_id("noid_a.zip", 1)
        b, _ = self.without_id("noid_b.zip", 2)
        na, nb = neon.NeonExport(str(a)), neon.NeonExport(str(b))
        self.assertEqual((na.recording_id, nb.recording_id), ("", ""), "the database join still sees no id")
        for n in (na, nb):
            self.assertIsInstance(n.store_key_source, str)
            self.assertRegex(n.store_key_source, r"^fp-[0-9a-f]{64}$")
        self.assertNotEqual(na.store_key_source, nb.store_key_source)
        keys = {annotations.store_key(n.store_key_source) for n in (na, nb)}
        self.assertEqual(len(keys), 2)
        with self.assertRaises(ValueError):                       # the empty id has no key at all any more (the server refuses it, see test_review_server)
            annotations.store_key("")
        self.assertTrue(any("no recording id" in w and "found again only for this same file" in w for w in na.warnings), na.warnings)

    def test_the_same_file_gives_the_same_source_also_as_a_copy(self):
        a, _ = self.without_id("noid_c.zip", 3)
        copy = self.dir / "noid_c copy.zip"
        shutil.copy(a, copy)
        self.assertEqual(neon.NeonExport(str(a)).store_key_source, neon.NeonExport(str(copy)).store_key_source)

    def test_the_fingerprint_changes_with_the_size_and_with_the_ends_of_the_file(self):
        a, _ = self.without_id("noid_d.zip", 4)
        n0 = neon.NeonExport(str(a)).store_key_source
        data = bytearray(a.read_bytes())
        data[10] ^= 1                                                               # inside the first 64 KB (the start of the video)
        first = self.dir / "noid_d_first.zip"
        first.write_bytes(bytes(data))
        self.assertNotEqual(neon.NeonExport(str(first)).store_key_source, n0)
        longer = self.dir / "noid_d_longer.zip"
        longer.write_bytes(a.read_bytes() + b"\0")                                  # a zip may carry trailing bytes
        self.assertNotEqual(neon.NeonExport(str(longer)).store_key_source, n0)

    def test_a_blank_recording_id_counts_as_none(self):
        p = self.dir / "blankid.zip"
        synthetic.build_export_zip(p, seconds=20, seed=5, deflate=False, info_overrides={"recording_id": "   "})
        n = neon.NeonExport(str(p))
        self.assertEqual(n.recording_id, "")
        self.assertTrue(n.store_key_source.startswith("fp-"))

    def test_the_session_carries_the_note(self):
        p, _ = self.without_id("noid_e.zip", 6)
        s = Session.open(p)
        self.assertTrue(any("no recording id" in n for n in s.notes))
        self.check_contract(s)


# =====================================================================================================================
# D12 / D17 - interval tables
# =====================================================================================================================
class IntervalTables(Base):
    def variant(self, name, base, text):
        p = self.dir / name
        synthetic.replace_member(_S["zip"], p, base, text.encode("utf-8"))
        return p

    def test_fixations_in_reverse_order_are_sorted_with_a_warning_and_keep_their_values(self):
        lines = synthetic.read_member(_S["zip"], "fixations.csv").decode("utf-8").splitlines()
        p = self.variant("revfix.zip", "fixations.csv", "\n".join([lines[0]] + lines[1:][::-1]) + "\n")
        n = neon.NeonExport(str(p))
        iv = n.intervals("fixations")
        truth = self.export["fixations"]
        self.assertEqual(list(iv.t0_ms), [(f["start_ns"] - self.export["start_ns"]) / 1e6 for f in truth])
        self.assertEqual(list(iv.extra["x_px"]), [f["x_px"] for f in truth])
        self.assertEqual(list(iv.t1_ms), [(f["end_ns"] - self.export["start_ns"]) / 1e6 for f in truth])
        self.assertEqual([w for w in n.warnings], ["The rows of the fixations table were not in time order; they have been sorted."])
        s = Session.open(p)
        t0 = list(next(ln for ln in s.lanes if ln.id == "fixations").t0_ms)
        self.assertEqual(t0, sorted(t0))

    def test_a_table_in_order_gets_no_warning(self):
        n = neon.NeonExport(str(_S["zip"]))
        for kind in ("fixations", "saccades", "blinks"):
            n.intervals(kind)
        n.events()
        n.pupil()
        self.assertEqual(n.warnings, [])

    def test_rows_with_an_unreadable_time_are_counted_in_intervals_events_and_eye_states(self):
        start = self.export["start_ns"]
        fix = synthetic.read_member(_S["zip"], "fixations.csv").decode("utf-8").rstrip("\n") + "\ns,r,99,1.786e+18,1.786e+18,10,1,2,3,4\n\ns,r,98,x\n"
        ev = synthetic.read_member(_S["zip"], "events.csv").decode("utf-8").rstrip("\n") + f"\nrid,1.786e+18,\"marker, \"\"one\"\"\",marker\nrid,{start + 5 * NS},two,marker\n\n"
        eye = synthetic.read_member(_S["zip"], "3d_eye_states.csv").decode("utf-8").rstrip("\n") + "\ns,r,oops,3.0,3.1\n\ns,r,1.5e18,3.0,3.1\n"
        p = self.dir / "unreadable.zip"
        synthetic.replace_member(_S["zip"], p, "fixations.csv", fix.encode("utf-8"))
        q = self.dir / "unreadable2.zip"
        synthetic.replace_member(p, q, "events.csv", ev.encode("utf-8"))
        r = self.dir / "unreadable3.zip"
        synthetic.replace_member(q, r, "3d_eye_states.csv", eye.encode("utf-8"))
        n = neon.NeonExport(str(r))
        self.assertEqual(len(n.intervals("fixations").t0_ms), len(self.export["fixations"]))
        self.assertIn("two", [e["name"] for e in n.events()])
        n.pupil()
        self.assertIn("2 rows of the fixations table had no readable time and were skipped.", n.warnings)
        self.assertIn("1 row of the events table had no readable time and was skipped.", n.warnings)
        self.assertIn("2 rows of the eye state table had no readable time and were skipped.", n.warnings)
        self.assertEqual(len(n.warnings), 3, "blank lines are not rows")

    def test_the_blink_id_column_is_read_and_empty_position_cells_are_still_mirrored(self):
        # Round 3 (D12): the real exports keep a position during a blink, so the 'blink id' column marks the blink samples (Gaze.blink); a position that
        # an export leaves empty is still NaN; an export without the column has no blink flags (None).
        n = neon.NeonExport(str(_S["zip"]))
        g = n.gaze()
        self.assertTrue(self.export["blinks"] and not any(math.isnan(x) for x in g.x))
        lines = synthetic.read_member(_S["zip"], "gaze.csv").decode("utf-8").splitlines()
        head = lines[0].split(",")
        ib, ix, iy = head.index("blink id"), head.index("gaze x [px]"), head.index("gaze y [px]")
        rows = [r.split(",") for r in lines[1:]]
        marked = [i for i, r in enumerate(rows) if r[ib]]
        self.assertTrue(marked)
        self.assertEqual([i for i, b in enumerate(g.blink) if b], marked)
        blanked = [list(r) for r in rows]
        for i in marked:
            blanked[i][ix], blanked[i][iy] = "", ""
        p = self.variant("blinkblank.zip", "gaze.csv", ",".join(head) + "\n" + "\n".join(",".join(r) for r in blanked) + "\n")
        g2 = neon.NeonExport(str(p)).gaze()
        self.assertEqual(sum(math.isnan(g2.x[i]) for i in marked), len(marked))
        self.assertEqual(list(g2.blink), list(g.blink))
        keep = [k for k, h in enumerate(head) if h != "blink id"]
        p = self.variant("noblinkcolumn.zip", "gaze.csv", "\n".join(",".join(r[k] for k in keep) for r in [head] + rows) + "\n")
        self.assertIsNone(neon.NeonExport(str(p)).gaze().blink)


# =====================================================================================================================
# D14 - time zones on a PC without a usable icu.dll
# =====================================================================================================================
class NoIcu(Base):
    def setUp(self):
        timeutil._check_zone.cache_clear()
        self.patches = [mock.patch.object(timeutil, "_icu", None), mock.patch.object(timeutil.ctypes, "WinDLL", side_effect=OSError("no dll"))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        timeutil._check_zone.cache_clear()

    def test_utc_works_without_icu(self):
        self.assertEqual(timeutil.validate_tz("UTC"), "UTC")
        self.assertEqual(timeutil.utc_offset_s(0, "UTC"), 0)
        self.assertEqual(timeutil.local_text(1_780_000_000 * NS, "UTC"), "2026-05-28T20:26:40+00:00")

    def test_every_other_zone_says_plainly_that_only_utc_works(self):
        for tz in ("Europe/Vienna", "Etc/UTC", "GMT"):
            with self.assertRaises(timeutil.TimeZoneError) as cm:
                timeutil.validate_tz(tz)
            text = str(cm.exception)
            self.assertIn("icu.dll", text)
            self.assertIn("time zone UTC", text)
            self.assertIn("UTC (not local time)", text)
            self.assertNotIn("Traceback", text)
        with self.assertRaises(timeutil.TimeZoneError):
            timeutil.local_text(0, "Europe/Vienna")

    def test_a_library_without_a_function_gives_the_same_plain_message_not_an_attribute_error(self):
        class Bare:
            """A library that loads but exports nothing."""
        timeutil._check_zone.cache_clear()
        with mock.patch.object(timeutil.ctypes, "WinDLL", return_value=Bare()):
            with self.assertRaises(timeutil.TimeZoneError) as cm:
                timeutil.validate_tz("Europe/Vienna")
            self.assertIn("icu.dll", str(cm.exception))
            self.assertEqual(timeutil.validate_tz("UTC"), "UTC")
        self.assertIsNone(timeutil._icu, "a half-declared library is not kept")

    def test_a_whole_session_opens_with_utc_and_refuses_vienna_in_plain_words(self):
        s = Session.open(_S["zip"], db_path=_S["db"], tz="UTC")
        d = self.check_contract(s)
        self.assertEqual(d["tz"], "UTC")
        rows = parse_table(s.table_csv([]))
        self.assertTrue(rows[1][1].endswith("+00:00"))
        self.assertTrue(s.label.startswith("Recording 2026-08-06"))
        with self.assertRaises(timeutil.TimeZoneError) as cm:
            Session.open(_S["zip"], tz="Europe/Vienna")
        self.assertIn("time zone UTC", str(cm.exception))


class IcuAvailable(Base):
    def test_utc_with_icu_gives_the_same_as_the_built_in_zone(self):
        timeutil._check_zone.cache_clear()
        self.assertEqual(timeutil.utc_offset_s(utc := 1_780_000_000 * NS, "UTC"), 0)
        self.assertEqual(timeutil.local_text(utc, "UTC"), "2026-05-28T20:26:40+00:00")
        self.assertEqual(timeutil.utc_offset_s(utc, "Europe/Vienna"), 7200)
        for bad in ("utc", "Utc", "UTC ", "UTC+1"):
            with self.assertRaises(timeutil.TimeZoneError, msg=bad):
                timeutil.validate_tz(bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
