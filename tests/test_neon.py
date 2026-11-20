"""Tests of gazewake/neon.py with synthetic exports (tests/synthetic.py). No real data.
Run:  python -I -B -X utf8 tests/test_neon.py        (GAZEWAKE_SKIP_SLOW=1 skips the 20-minute timing test)"""
import json
import math
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import synthetic  # noqa: E402
from gazewake import neon, zipmember  # noqa: E402

NS = 1_000_000_000


def exact_ms(delta_ns: int) -> float:
    return float(Fraction(delta_ns, 1_000_000))


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw näon ")                  # a space and an umlaut in the folder name
        cls.dir = Path(cls.tmp.name)
        cls.path = cls.dir / "export.zip"
        cls.info = synthetic.build_export_zip(cls.path, seconds=60, markers=(("synthetic marker", 12.5),))
        cls.neon = neon.NeonExport(str(cls.path))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def build(self, name, **kw):
        p = self.dir / name
        return p, synthetic.build_export_zip(p, **kw)


class Opening(Base):
    def test_basic_attributes(self):
        n = self.neon
        self.assertEqual(n.start_ns, self.info["start_ns"])
        self.assertEqual(n.duration_ns, self.info["duration_ns"])
        self.assertEqual(n.recording_id, self.info["recording_id"])
        self.assertEqual(n.video.size, self.info["video_len"])
        self.assertEqual(n.warnings, [])

    def test_video_is_found_by_its_local_header_not_the_central_one(self):
        zi = zipfile.ZipFile(self.path).getinfo(self.info["folder"] + self.info["video_name"])
        with open(self.path, "rb") as f:
            f.seek(zi.header_offset)
            local_extra_len = struct.unpack("<H", f.read(30)[28:30])[0]
        self.assertGreater(local_extra_len, len(zi.extra))                  # the fixture really is the tricky case
        self.assertEqual(zipmember.read_range(self.neon.video, 0, self.neon.video.size), self.info["video_bytes"])
        self.assertEqual(zipmember.read_range(self.neon.video, 500, 20), self.info["video_bytes"][500:520])

    def test_the_other_members_are_deflated_and_the_layout_is_the_real_one(self):
        with zipfile.ZipFile(self.path) as zf:
            kinds = {i.filename.rsplit("/", 1)[-1]: i.compress_type for i in zf.infolist()}
            self.assertEqual(kinds[self.info["video_name"]], zipfile.ZIP_STORED)
            self.assertEqual(kinds["gaze.csv"], zipfile.ZIP_DEFLATED)
            self.assertIn("sections.csv", [i.filename for i in zf.infolist()])          # top level
            self.assertTrue(self.info["folder"].endswith("/"))

    def test_random_video_bytes_give_unknown_video_facts_not_an_error(self):
        vi = self.neon.video_info
        self.assertEqual(set(vi), {"width", "height", "fps", "frames", "duration_s", "index_before_data"})
        self.assertTrue(all(v is None for v in vi.values()), vi)

    def test_defaults_when_the_video_index_is_unreadable(self):
        g = self.neon.gaze()
        self.assertEqual((g.width_px, g.height_px), neon.DEFAULT_SCENE_SIZE)

    def test_info_without_a_duration_uses_the_frame_times(self):
        p, info = self.build("noduration.zip", seconds=10)
        d = json.loads(zipfile.ZipFile(p).read(info["folder"] + "info.json").decode())
        del d["duration"]
        q = self.dir / "noduration2.zip"
        synthetic.replace_member(p, q, "info.json", json.dumps(d).encode())
        n = neon.NeonExport(str(q))
        self.assertEqual(n.duration_ns, (info["frame_ns"][-1] - info["start_ns"]) + (info["frame_ns"][-1] - info["frame_ns"][-2]))

    def test_str_and_path_objects_are_accepted(self):
        self.assertEqual(neon.NeonExport(self.path).start_ns, self.info["start_ns"])


class Tables(Base):
    def test_world_times_are_exact(self):
        off = self.neon.world_offsets_ns()
        self.assertEqual(list(off), [t - self.info["start_ns"] for t in self.info["frame_ns"]])
        self.assertEqual(off[0], 0)
        ms = self.neon.world_ms()
        self.assertEqual(ms.typecode, "d")
        self.assertEqual(list(ms), [exact_ms(o) for o in off])

    def test_gaze_matches_what_was_written(self):
        g = self.neon.gaze()
        info = self.info
        self.assertEqual((g.t_ms.typecode, g.x.typecode, g.y.typecode, g.worn.typecode), ("d", "f", "f", "B"))
        self.assertEqual(len(g.t_ms), info["n_gaze"])
        self.assertEqual(list(g.t_ms), [exact_ms(t - info["start_ns"]) for t in info["gaze_ns"]])      # integer subtraction first: no float noise
        for i in range(0, info["n_gaze"], 7):
            for got, want in ((g.x[i], info["gaze_x"][i]), (g.y[i], info["gaze_y"][i])):
                if want is None:
                    self.assertTrue(math.isnan(got), i)
                else:
                    self.assertAlmostEqual(got, want, delta=2e-3)
        self.assertEqual(list(g.worn), info["gaze_worn"])
        self.assertEqual(g.blink.typecode, "B")
        self.assertEqual(list(g.blink), [1 if b else 0 for b in info["gaze_blink"]])            # the 'blink id' column is read: 1 = the sample lies in a blink
        self.assertTrue(any(g.blink) and not all(g.blink))
        self.assertFalse(any(math.isnan(v) for v in g.x), "like the real exports, the generator keeps a gaze position during a blink")
        self.assertTrue(any(v == 0 for v in g.worn), "the glasses are off for a moment")

    def test_gaze_starts_after_the_first_frame_and_ends_before_the_last(self):
        g = self.neon.gaze()
        self.assertGreater(g.t_ms[0], 1500)
        self.assertLess(g.t_ms[-1], self.neon.world_ms()[-1])

    def test_fixations_saccades_blinks(self):
        info, start = self.info, self.info["start_ns"]
        fx = self.neon.intervals("fixations")
        self.assertEqual(len(fx.t0_ms), len(info["fixations"]))
        self.assertEqual(list(fx.t0_ms), [exact_ms(f["start_ns"] - start) for f in info["fixations"]])
        self.assertEqual(list(fx.t1_ms), [exact_ms(f["end_ns"] - start) for f in info["fixations"]])
        self.assertEqual(set(fx.extra), {"x_px", "y_px", "duration_ms"})
        self.assertEqual(list(fx.extra["x_px"]), [f["x_px"] for f in info["fixations"]])
        self.assertEqual(list(fx.extra["duration_ms"]), [f["duration_ms"] for f in info["fixations"]])
        sc = self.neon.intervals("saccades")
        self.assertEqual(set(sc.extra), {"amplitude_deg", "peak_velocity_px_s"})
        self.assertEqual(list(sc.extra["amplitude_deg"]), [s["amplitude_deg"] for s in info["saccades"]])
        self.assertEqual(list(sc.extra["peak_velocity_px_s"]), [s["peak_velocity_px_s"] for s in info["saccades"]])
        bl = self.neon.intervals("blinks")
        self.assertEqual(set(bl.extra), {"duration_ms"})
        self.assertEqual(list(bl.extra["duration_ms"]), [b["duration_ms"] for b in info["blinks"]])
        for iv in (fx, sc, bl):
            self.assertTrue(all(b >= a for a, b in zip(iv.t0_ms, iv.t1_ms)))
            self.assertTrue(all(a.typecode == "d" for a in (iv.t0_ms, iv.t1_ms, *iv.extra.values())))

    def test_events(self):
        ev = self.neon.events()
        self.assertEqual([e["name"] for e in ev], ["recording.begin", "synthetic marker", "recording.end"])
        self.assertEqual([e["t_ms"] for e in ev], [exact_ms(e["t_ns"] - self.info["start_ns"]) for e in self.info["events"]])
        self.assertEqual(ev[1]["type"], "marker")

    def test_unknown_interval_kind(self):
        with self.assertRaises(ValueError):
            self.neon.intervals("pursuits")


class Pupil(Base):
    def expected(self, info, step_ms):
        step_ns = round(step_ms * 1e6)
        bins = {}
        for t, l, r in zip(info["pupil"]["ns"], info["pupil"]["left"], info["pupil"]["right"]):
            b = (t - info["start_ns"]) // step_ns
            a = bins.setdefault(b, ([], []))
            if l is not None:
                a[0].append(l)
            if r is not None:
                a[1].append(r)
        return bins, step_ns

    def check(self, step_ms):
        t, left, right = self.neon.pupil(step_ms)
        bins, step_ns = self.expected(self.info, step_ms)
        lo, hi = min(bins), max(bins)
        self.assertEqual(len(t), hi - lo + 1)
        for k, b in enumerate(range(lo, hi + 1)):
            self.assertAlmostEqual(t[k], (b + 0.5) * step_ms, places=6)
            ls, rs = bins.get(b, ([], []))
            for got, vals in ((left[k], ls), (right[k], rs)):
                if vals:
                    self.assertAlmostEqual(got, sum(vals) / len(vals), places=9)
                else:
                    self.assertTrue(math.isnan(got), (step_ms, b))
        return t, left, right

    def test_default_and_other_bin_sizes(self):
        self.check(100.0)
        self.check(1000)
        self.check(250.0)

    def test_empty_bins_are_nan(self):
        t, left, right = self.neon.pupil()
        self.assertTrue(any(math.isnan(v) for v in left), "blinks (>= 100 ms) leave empty bins")

    def test_none_without_the_member(self):
        p, _ = self.build("nopupil.zip", seconds=10, with_pupil=False)
        self.assertIsNone(neon.NeonExport(str(p)).pupil())

    def test_bad_step(self):
        for bad in (0, -1, math.nan, math.inf, "100", True, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.neon.pupil(bad)


class MissingOptionalTables(Base):
    def test_absent_tables_give_empty_results(self):
        p = self.dir / "slim.zip"
        synthetic.build_export_zip(p, seconds=10, faults=("no:fixations.csv", "no:saccades.csv", "no:blinks.csv", "no:events.csv", "no:3d_eye_states.csv"))
        n = neon.NeonExport(str(p))
        for kind in ("fixations", "saccades", "blinks"):
            iv = n.intervals(kind)
            self.assertEqual((len(iv.t0_ms), len(iv.t1_ms)), (0, 0))
            self.assertTrue(all(len(a) == 0 for a in iv.extra.values()))
        self.assertEqual(n.events(), [])
        self.assertIsNone(n.pupil())
        self.assertGreater(len(n.gaze().t_ms), 0)


class Caching(Base):
    def test_results_are_cached(self):
        self.assertIs(self.neon.gaze(), self.neon.gaze())
        self.assertIs(self.neon.world_ms(), self.neon.world_ms())
        self.assertIs(self.neon.intervals("fixations"), self.neon.intervals("fixations"))
        self.assertIs(self.neon.pupil(), self.neon.pupil())
        self.assertIsNot(self.neon.pupil(100.0), self.neon.pupil(200.0))

    def test_eight_threads_cause_one_parse(self):
        n = neon.NeonExport(str(self.path))
        calls, lock = [], threading.Lock()
        original = neon.NeonExport._parse_gaze

        def slow(self_, rd):
            with lock:
                calls.append(threading.get_ident())
            time.sleep(0.4)                                                 # long enough for every thread to arrive
            return original(self_, rd)
        barrier, results = threading.Barrier(8), []

        def work():
            barrier.wait()
            results.append(n.gaze())
        with mock.patch.object(neon.NeonExport, "_parse_gaze", autospec=True, side_effect=slow):
            threads = [threading.Thread(target=work) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(20)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(results), 8)
        self.assertTrue(all(r is results[0] for r in results))

    def test_a_slow_gaze_parse_does_not_block_the_other_tables(self):
        n = neon.NeonExport(str(self.path))
        started, release = threading.Event(), threading.Event()
        original = neon.NeonExport._parse_gaze

        def blocked(self_, rd):
            started.set()
            release.wait(20)
            return original(self_, rd)
        with mock.patch.object(neon.NeonExport, "_parse_gaze", autospec=True, side_effect=blocked):
            t = threading.Thread(target=n.gaze)
            t.start()
            self.assertTrue(started.wait(10))
            t0 = time.time()
            self.assertGreater(len(n.world_ms()), 0)
            self.assertGreater(len(n.events()), 0)
            self.assertLess(time.time() - t0, 2.0)
            release.set()
            t.join(20)

    def test_a_failed_parse_is_not_remembered(self):
        n = neon.NeonExport(str(self.path))
        original = neon.NeonExport._parse_gaze
        attempts = []

        def flaky(self_, rd):
            attempts.append(1)
            if len(attempts) == 1:
                raise neon.NeonError("The gaze table could not be read just now.")
            return original(self_, rd)
        with mock.patch.object(neon.NeonExport, "_parse_gaze", autospec=True, side_effect=flaky):
            with self.assertRaises(neon.NeonError):
                n.gaze()
            self.assertGreater(len(n.gaze().t_ms), 0)
        self.assertEqual(len(attempts), 2)


class ErrorPaths(Base):
    def fails(self, path, *needles):
        with self.assertRaises(neon.NeonError) as cm:
            neon.NeonExport(str(path))
        text = str(cm.exception)
        self.assertNotIn(str(self.dir), text)
        self.assertNotIn(self.dir.name, text)
        self.assertNotIn("Traceback", text)
        for needle in needles:
            self.assertIn(needle, text)
        return text

    def test_not_a_zip(self):
        p = self.dir / "text.zip"
        p.write_text("this is just text, not a zip", encoding="utf-8")
        self.fails(p, "not a zip file")
        q = self.dir / "empty.zip"
        q.write_bytes(b"")
        self.fails(q, "not a zip file")

    def test_damaged_zip(self):
        data = self.path.read_bytes()
        p = self.dir / "cut.zip"
        p.write_bytes(data[: len(data) // 2])                                  # the index at the end is missing
        self.fails(p, "damaged or incomplete", "again")

    def test_file_missing_or_a_folder(self):
        self.fails(self.dir / "nothing.zip", "could not be found")
        self.fails(self.dir, "could not be opened")

    def test_missing_members_are_named(self):
        for member, word in (("gaze.csv", "gaze.csv"), ("world_timestamps.csv", "world_timestamps.csv"), ("info.json", "info.json"), ("video", "scene video")):
            p = self.dir / f"no_{member}.zip"
            synthetic.build_export_zip(p, seconds=5, faults=(f"no:{member}",))
            self.fails(p, word, "missing", "Timeseries Data + Scene Video")

    def test_several_videos(self):
        p = self.dir / "two_videos.zip"
        synthetic.build_export_zip(p, seconds=5, faults=("two_videos",))
        self.fails(p, "2 videos", "one recording at a time")

    def test_compressed_video_has_the_message_from_the_brief(self):
        p = self.dir / "compressed.zip"
        synthetic.build_export_zip(p, seconds=5, faults=("compressed_video",))
        self.fails(p, "video inside this export is compressed", "GazeWake needs the uncompressed export 'Timeseries Data + Scene Video'")

    def test_encrypted_video(self):
        p, info = self.build("enc.zip", seconds=5)
        name = info["folder"] + info["video_name"]
        with zipfile.ZipFile(p) as zf:
            header_offset = zf.getinfo(name).header_offset
        data = bytearray(p.read_bytes())
        data[header_offset + 6] |= 1                                           # general purpose bit 0 = encrypted, in the local header ...
        i = data.find(b"PK")
        while i >= 0:                                                          # ... and in the central directory entry of the video
            n = struct.unpack_from("<H", data, i + 28)[0]
            if bytes(data[i + 46:i + 46 + n]).decode() == name:
                data[i + 8] |= 1
            i = data.find(b"PK", i + 4)
        q = self.dir / "enc2.zip"
        q.write_bytes(bytes(data))
        self.fails(q, "password")

    def test_info_problems(self):
        p = self.dir / "nostart.zip"
        synthetic.build_export_zip(p, seconds=5, faults=("no_start_time",))
        self.fails(p, "no start time")
        p = self.dir / "badjson.zip"
        synthetic.build_export_zip(p, seconds=5, faults=("bad_info_json",))
        self.fails(p, "info.json", "cannot be read")
        for body in (b"[1, 2]", b'{"start_time": "soon"}', b'{"start_time": -5}', b'{"start_time": true}', b'{"start_time": null}'):
            q = self.dir / "weird.zip"
            synthetic.replace_member(self.path, q, "info.json", body)
            self.fails(q, "info.json")

    def test_empty_gaze_table(self):
        p = self.dir / "emptygaze.zip"
        synthetic.build_export_zip(p, seconds=5, faults=("empty_gaze",))
        self.fails(p, "gaze.csv", "no rows")
        q = self.dir / "noheader.zip"
        synthetic.replace_member(self.path, q, "gaze.csv", b"")
        self.fails(q, "gaze.csv", "empty")

    def test_empty_world_table(self):
        q = self.dir / "noframes.zip"
        synthetic.replace_member(self.path, q, "world_timestamps.csv", b"section id,recording id,timestamp [ns]\n")
        self.fails(q, "world_timestamps.csv", "no rows")

    def test_several_recordings(self):
        p = self.dir / "two.zip"
        synthetic.build_export_zip(p, seconds=5, faults=("two_recordings",))
        self.fails(p, "more than one recording")

    def test_missing_column_is_named(self):
        q = self.dir / "nocol.zip"
        synthetic.replace_member(self.path, q, "gaze.csv", b"section id,recording id,timestamp [ns],gaze y [px]\nx,y,1,2\n")
        self.fails(q, "gaze.csv", "gaze x [px]")

    def test_damaged_table_content_becomes_a_plain_error_at_parse_time(self):
        p, info = self.build("rot.zip", seconds=20)
        data = bytearray(p.read_bytes())
        with zipfile.ZipFile(p) as zf:
            zi = zf.getinfo(info["folder"] + "gaze.csv")
        with open(p, "rb") as f:
            f.seek(zi.header_offset)
            head = f.read(30)
        start = zi.header_offset + 30 + struct.unpack("<H", head[26:28])[0] + struct.unpack("<H", head[28:30])[0]
        mid = start + zi.compress_size // 2
        for k in range(40):
            data[mid + k] ^= 0xFF
        q = self.dir / "rot2.zip"
        q.write_bytes(bytes(data))
        n = neon.NeonExport(str(q))                                           # the start is fine: opening succeeds
        with self.assertRaises(neon.NeonError) as cm:
            n.gaze()
        self.assertIn("gaze.csv", str(cm.exception))
        self.assertIn("damaged", str(cm.exception))
        self.assertNotIn(str(self.dir), str(cm.exception))
        with self.assertRaises(neon.NeonError):                                # still an error the second time (not cached)
            n.gaze()

    def test_unreadable_rows_are_skipped_and_reported(self):
        header = ",".join(synthetic.GAZE_HEADER)
        start = self.info["start_ns"]
        rows = [f"s,r,{start + 2 * NS},10.5,20.5,,,,,1,,,,", "s,r,notanumber,1,2,,,,,1,,,,", f"s,r,{start + 3 * NS},,,,,,,0,,,,", "", f"s,r,{start + 2 * NS + 5_000_000},11,21,,,,,TRUE,,,,"]
        q = self.dir / "rows.zip"
        synthetic.replace_member(self.path, q, "gaze.csv", ("﻿" + header + "\r\n" + "\r\n".join(rows) + "\r\n").encode("utf-8"))
        n = neon.NeonExport(str(q))
        g = n.gaze()
        self.assertEqual(list(g.t_ms), [2000.0, 2005.0, 3000.0])                # sorted, the bad row dropped
        self.assertEqual(list(g.worn), [1, 1, 0])
        self.assertTrue(math.isnan(g.x[2]) and math.isnan(g.y[2]))
        self.assertAlmostEqual(g.x[0], 10.5)
        self.assertEqual(len(n.warnings), 2)
        self.assertTrue(any("no readable time" in w for w in n.warnings))
        self.assertTrue(any("sorted" in w for w in n.warnings))

    def test_frame_times_out_of_order(self):
        start = self.info["start_ns"]
        body = "section id,recording id,timestamp [ns]\ns,r,%d\ns,r,%d\ns,r,%d\n" % (start, start + 40_000_000, start + 20_000_000)
        q = self.dir / "worldorder.zip"
        synthetic.replace_member(self.path, q, "world_timestamps.csv", body.encode())
        n = neon.NeonExport(str(q))
        with self.assertRaises(neon.NeonError) as cm:
            n.world_ms()
        self.assertIn("not in time order", str(cm.exception))

    def test_interval_duration_falls_back_to_end_minus_start(self):
        start = self.info["start_ns"]
        body = "section id,recording id,blink id,start timestamp [ns],end timestamp [ns]\ns,r,1,%d,%d\ns,r,2,x,y\n" % (start + NS, start + NS + 150_000_000)
        q = self.dir / "blinks.zip"
        synthetic.replace_member(self.path, q, "blinks.csv", body.encode())
        iv = neon.NeonExport(str(q)).intervals("blinks")
        self.assertEqual((list(iv.t0_ms), list(iv.t1_ms), list(iv.extra["duration_ms"])), ([1000.0], [1150.0], [150.0]))


class ClipSidecar(Base):
    def test_the_clip_named_by_the_environment_brings_its_frame_times(self):
        clip = self.dir / "fake clip.mp4"
        clip.write_bytes(b"not really an mp4 " * 50)
        pts = [i * 40.0 for i in range(100)]
        (self.dir / "fake clip.frames.json").write_text(json.dumps({"fps": 25, "pts_ms": pts}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"GAZEWAKE_TEST_CLIP": str(clip)}):
            self.assertEqual(synthetic.test_clip()[1], pts)
            p, info = self.build("withclip.zip", video_bytes=clip.read_bytes(), seconds=30)
            self.assertEqual(info["n_frames"], 100)                                   # the clip's frames, not the 900 of 30 s at 30 fps
            self.assertEqual(len(neon.NeonExport(str(p)).world_ms()), 100)
            self.assertEqual(self.build("otherbytes.zip", video_bytes=b"other bytes", seconds=5)[1]["n_frames"], 150)
            self.assertEqual(self.build("randombytes.zip", seconds=5)[1]["n_frames"], 150)
        with mock.patch.dict(os.environ):
            os.environ.pop("GAZEWAKE_TEST_CLIP", None)
            self.assertIsNone(synthetic.test_clip())
            self.assertEqual(self.build("noenv.zip", video_bytes=clip.read_bytes(), seconds=5)[1]["n_frames"], 150)


@unittest.skipUnless(synthetic.test_clip(), "set GAZEWAKE_TEST_CLIP to the synthetic clip to run this")
class RealClip(unittest.TestCase):
    def test_the_index_of_a_real_mp4_is_read_and_agrees_with_the_frame_times(self):
        video, pts = synthetic.test_clip()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "clip.zip"
            info = synthetic.build_export_zip(p, video_bytes=video, frame_times_ms=pts)
            n = neon.NeonExport(str(p))
            vi = n.video_info
            self.assertGreater(vi["width"], 0)
            self.assertGreater(vi["height"], 0)
            self.assertTrue(vi["index_before_data"])
            self.assertEqual(vi["frames"], len(pts))
            self.assertEqual(len(n.world_ms()), len(pts))
            self.assertEqual(list(n.world_ms()), [exact_ms(t - info["start_ns"]) for t in info["frame_ns"]])
            for got, want in zip(n.world_ms(), pts):
                self.assertAlmostEqual(got, want, places=5)
            g = n.gaze()
            self.assertEqual((g.width_px, g.height_px), (vi["width"], vi["height"]))
            self.assertEqual(n.video.size, len(video))


@unittest.skipIf(os.environ.get("GAZEWAKE_SKIP_SLOW") == "1", "GAZEWAKE_SKIP_SLOW=1")
class Timing(unittest.TestCase):
    def test_twenty_minutes_parse_in_well_under_ten_seconds(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "long.zip"
            t = time.perf_counter()
            info = synthetic.build_export_zip(p, seconds=1200)
            built = time.perf_counter() - t
            times = {}
            t = time.perf_counter()
            n = neon.NeonExport(str(p))
            times["open"] = time.perf_counter() - t
            for name, fn in (("world", n.world_ms), ("gaze", n.gaze), ("pupil", n.pupil), ("fixations", lambda: n.intervals("fixations")),
                             ("saccades", lambda: n.intervals("saccades")), ("blinks", lambda: n.intervals("blinks")), ("events", n.events)):
                t = time.perf_counter()
                fn()
                times[name] = time.perf_counter() - t
            print(f"\n  20-minute export: {info['n_gaze']} gaze rows, zip {p.stat().st_size / 1e6:.0f} MB, built in {built:.1f} s; parse times (s): "
                  + ", ".join(f"{k} {v:.2f}" for k, v in times.items()))
            self.assertGreater(info["n_gaze"], 230_000)
            self.assertEqual(len(n.gaze().t_ms), info["n_gaze"])
            self.assertLess(times["gaze"], 10.0)
            self.assertLess(times["pupil"], 10.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
