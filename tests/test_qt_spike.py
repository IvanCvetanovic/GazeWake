"""Tests of the Qt spike (gazewake_qt): the data layer, the zip reader, the frame table and the master clock, the frame-accurate player on PyAV and its
QObject wrapper, and the window: the design tokens and the style sheet, the numbers behind the timeline, the main window with its docks, the video views, the
timeline, the keys and the headless self test. Everything here is made up (tests/synthetic.py and a small clip that PyAV encodes in a throw-away folder); no real recording is involved.

Which tests run depends on what is installed, so the normal standard-library suite stays green:
  * the data layer, the zip reader, the frame table, the clock, the cache and the package rules need nothing outside the standard library and run everywhere;
  * the player needs PyAV (the package `av`): skipped without it;
  * the design tokens, the contrast rules, the style sheet text and the timeline numbers (gazewake_qt/theme.py and scale.py) need nothing outside the standard library too;
  * the Qt wrapper and the window need PyAV and PySide6: skipped without them. The tests run on the offscreen platform (no screen needed).
Run (default Python, most tests skip):   python -I -B -X utf8 tests/test_qt_spike.py
Run (the virtual environment of the spike, everything):   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_qt_spike.py
"""
import ast
import contextlib
import hashlib
import io
import math
import os
import random
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")             # before PySide6 is imported: no real screen is needed

try:
    import av  # noqa: F401
    HAVE_AV = True
except ImportError:
    HAVE_AV = False
try:
    import PySide6.QtCore  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

import synthetic  # noqa: E402
from gazewake import zipmember  # noqa: E402
from gazewake_qt import data, player, scale, selftest, theme  # noqa: E402

N_FRAMES, GOP, SIZE = 150, 25, (320, 240)
STATE: dict = {}


def setUpModule():
    home = tempfile.TemporaryDirectory(prefix="gw_qt_home_")
    unittest.addModuleCleanup(home.cleanup)
    env = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": home.name})             # nothing of these tests reaches the person's own folder (marks, time shifts, features.txt)
    env.start()
    unittest.addModuleCleanup(env.stop)
    tmp = tempfile.TemporaryDirectory(prefix="gw_qt_")
    STATE["tmp"] = tmp
    root = Path(tmp.name)
    plain = synthetic.build_export_zip(root / "plain.zip", seconds=8, deflate=False)           # a video that is only random bytes: for the tables and the zip reader
    STATE["plain"] = plain
    if HAVE_AV:
        from gazewake_qt import makeclip
        pts = makeclip.irregular_times(N_FRAMES, 11)
        clip = root / "clip.mp4"
        makeclip.make_clip(clip, pts, width=SIZE[0], height=SIZE[1], gop=GOP, b_frames=2, bitrate=2_000_000, noise_rows=40)
        STATE["clip"], STATE["pts"] = clip, pts
        STATE["video"] = synthetic.build_export_zip(root / "video.zip", video_bytes=clip.read_bytes(), frame_times_ms=pts, deflate=False)
        import qt_long_helpers                                       # a clip like the public Neon samples (no B-frames, closed GOP of 60, 30 fps with 1 ms jitter): see its docstring
        STATE["neon_like"] = qt_long_helpers.neon_like_export(root / "neon_like.zip", n_frames=N_FRAMES)


def tearDownModule():
    STATE["tmp"].cleanup()


def qt_app():
    """The one QApplication of the test process (a bare QCoreApplication cannot show widgets, and only one application may exist). Offscreen, with fonts."""
    from gazewake_qt import appearance
    appearance.prepare_offscreen(screen=appearance.SELFTEST_SCREEN)         # these windows open at 1480 x 940: the virtual screen is a big one, named here (the platform's own is 800 x 800)
    return appearance.make_app()


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------------------------------------------------------------------------ no extra packages needed
class DataLayer(unittest.TestCase):
    """data.load reads an export through the existing gazewake code; the numbers must be the ones the generator wrote."""

    @classmethod
    def setUpClass(cls):
        cls.info = STATE["plain"]
        cls.rec = data.load(cls.info["path"])

    def test_the_frame_table_and_the_times_are_the_generators(self):
        rec, info = self.rec, self.info
        self.assertEqual(rec.n_frames, info["n_frames"])
        self.assertEqual(rec.start_ns, info["start_ns"])
        for i in (0, 1, rec.n_frames // 2, rec.n_frames - 1):
            self.assertAlmostEqual(rec.frame_ms[i], (info["frame_ns"][i] - info["start_ns"]) / 1e6, places=6)
        self.assertAlmostEqual(rec.duration_ms, info["duration_ns"] / 1e6, places=3)
        self.assertTrue(rec.start_iso.endswith("Z") and rec.start_iso.startswith("20"))
        self.assertTrue(rec.label)

    def test_gaze_fixations_saccades_blinks_and_events(self):
        rec, info = self.rec, self.info
        self.assertEqual(len(rec.gaze.t_ms), len(info["gaze_ns"]))
        self.assertEqual(sum(1 for b in info["gaze_blink"] if b), sum(rec.gaze.blink))
        self.assertEqual(len(rec.fixations.t0_ms), len(info["fixations"]))
        self.assertEqual(len(rec.saccades.t0_ms), len(info["saccades"]))
        self.assertEqual(len(rec.blinks.t0_ms), len(info["blinks"]))
        self.assertEqual(len(rec.events), len(info["events"]))
        self.assertEqual({"t_ms", "name", "type"}, set(rec.events[0]))
        self.assertTrue({"x_px", "y_px", "duration_ms"} <= set(rec.fixations.extra))

    def test_signal_tracks_are_the_pupil_and_the_imu_columns(self):
        ids = {t.id for t in self.rec.tracks}
        self.assertTrue({"gaze_pupil_left_mm", "gaze_pupil_right_mm"} <= ids, ids)
        imu = [t for t in self.rec.tracks if t.group == "IMU"]
        self.assertGreaterEqual(len(imu), 10)
        for t in imu:
            self.assertEqual(len(t.t_ms), len(t.v))
            self.assertGreater(len(t.t_ms), 100)
            self.assertTrue(all(b > a for a, b in zip(t.t_ms, list(t.t_ms)[1:])), t.id)
        self.assertEqual(len(data.load(self.info["path"], imu=False).tracks), len(self.rec.tracks) - len(imu))

    def test_the_video_is_located_inside_the_zip(self):
        member = self.rec.video
        self.assertEqual(member.size, self.info["video_len"])
        with open(member.zip_path, "rb") as f:
            f.seek(member.offset)
            self.assertEqual(f.read(member.size), self.info["video_bytes"])

    def test_queries_by_time(self):
        rec = self.rec
        self.assertEqual(rec.frame_index_at(-5.0), 0)
        self.assertEqual(rec.frame_index_at(rec.frame_ms[10]), 10)
        self.assertEqual(rec.frame_index_at(rec.frame_ms[10] + 0.001), 10)
        self.assertEqual(rec.frame_index_at(rec.frame_ms[10] - 0.001), 9)
        self.assertEqual(rec.frame_index_at(1e9), rec.n_frames - 1)
        self.assertIsNone(rec.gaze_index_at(rec.gaze.t_ms[0] - 1.0))
        self.assertEqual(rec.gaze_index_at(rec.gaze.t_ms[7]), 7)
        self.assertIsNone(rec.gaze_at(rec.gaze.t_ms[-1] + 500.0), "after the last sample, a sample older than 50 ms is not the gaze at that moment")
        self.assertIsNotNone(rec.gaze_at(rec.gaze.t_ms[-1] + 20.0))
        x, y, worn, blink = rec.gaze_at(rec.gaze.t_ms[7] + 1.0)
        self.assertIn(worn, (True, False))
        row = 3
        self.assertEqual(rec.interval_at("fixations", rec.fixations.t0_ms[row] + 0.0001), row)
        self.assertIsNone(rec.interval_at("fixations", rec.fixations.t0_ms[0] - 10.0))
        with self.assertRaises(ValueError):
            rec.interval_at("nothing", 0.0)

    def test_bad_files_give_plain_sentences(self):
        tmp = Path(STATE["tmp"].name)
        (tmp / "not_a_zip.zip").write_bytes(b"this is not a zip file")
        for path in (tmp / "not_a_zip.zip", tmp / "missing.zip"):
            with self.assertRaises(data.LoadError) as ctx:
                data.load(path)
            self.assertTrue(str(ctx.exception).endswith("."), str(ctx.exception))
            self.assertNotIn("Traceback", str(ctx.exception))
        with self.assertRaises(data.LoadError):
            data.load("//computer/share/walk.zip")


class ZipMemberReader(unittest.TestCase):
    """The file object that PyAV reads the video through: a plain range of the zip file, which is only ever opened for reading."""

    @classmethod
    def setUpClass(cls):
        cls.info = STATE["plain"]
        cls.member = zipmember.locate_stored(cls.info["path"], zipmember.find_member(cls.info["path"], ".mp4"))
        cls.bytes = cls.info["video_bytes"]

    def test_reads_exactly_the_video_bytes(self):
        with player.ZipMemberFile(self.member) as f:
            self.assertEqual(f.read(), self.bytes)
            self.assertEqual(f.read(10), b"")
            self.assertEqual(f.tell(), len(self.bytes))
        with io.BufferedReader(player.ZipMemberFile(self.member), 4096) as f:
            self.assertEqual(f.read(100), self.bytes[:100])
            f.seek(1234)
            self.assertEqual(f.read(77), self.bytes[1234:1311])
            f.seek(-50, io.SEEK_END)
            self.assertEqual(f.read(), self.bytes[-50:])
            self.assertEqual(f.seek(0, io.SEEK_END), len(self.bytes), "the size is asked with a seek to the end")

    def test_seek_rules(self):
        with player.ZipMemberFile(self.member) as f:
            self.assertEqual(f.seek(10), 10)
            self.assertEqual(f.seek(5, io.SEEK_CUR), 15)
            self.assertEqual(f.read(4), self.bytes[15:19])
            self.assertEqual(f.seek(len(self.bytes) + 100), len(self.bytes) + 100)
            self.assertEqual(f.read(5), b"", "past the end of the member nothing is read (the bytes of the zip behind it are not)")
            with self.assertRaises(ValueError):
                f.seek(-1)
            self.assertTrue(f.readable() and f.seekable() and not f.writable())

    def test_the_zip_is_not_touched_and_nothing_is_written(self):
        path = Path(self.info["path"])
        before = (sha256(path), path.stat().st_mtime_ns, sorted(os.listdir(path.parent)))
        with io.BufferedReader(player.ZipMemberFile(self.member), 65536) as f:
            while f.read(100_000):
                pass
        self.assertEqual((sha256(path), path.stat().st_mtime_ns, sorted(os.listdir(path.parent))), before)
        with zipfile.ZipFile(path) as zf:
            self.assertIsNone(zf.testzip())

    def test_open_source_accepts_a_member_a_path_and_a_callable(self):
        clip = Path(STATE["tmp"].name) / "plain_copy.bin"
        clip.write_bytes(self.bytes)
        for source in (self.member, str(clip), lambda: open(clip, "rb")):
            with player.open_source(source) as f:
                self.assertEqual(f.read(64), self.bytes[:64])


class FrameTableAndClock(unittest.TestCase):
    def test_frame_table_lookup(self):
        table = player.FrameTable([0.0, 33.0, 70.0, 100.0])
        self.assertEqual([table.index_at(x) for x in (-5.0, 0.0, 32.999, 33.0, 69.9, 70.0, 99.99, 100.0, 5000.0)], [0, 0, 0, 1, 1, 2, 2, 3, 3])
        self.assertEqual(table.index_at(33.0 - 1e-9), 1, "float noise of a table made from integer nanoseconds must not push a frame back")
        self.assertAlmostEqual(table.duration_ms, 130.0)
        self.assertEqual(len(table), 4)
        with self.assertRaises(ValueError):
            player.FrameTable([0.0, 10.0, 10.0])
        with self.assertRaises(ValueError):
            player.FrameTable([])

    def test_clock_reanchors_on_every_change_and_never_drifts(self):
        now = [100.0]
        clock = player.MasterClock(lambda: now[0])
        self.assertEqual(clock.position_ms(), 0.0)
        now[0] += 5.0
        self.assertEqual(clock.position_ms(), 0.0, "stopped clock stands still")
        clock.set_position(1000.0)
        clock.play()
        now[0] += 2.0
        self.assertAlmostEqual(clock.position_ms(), 3000.0)
        clock.set_speed(2.0)
        now[0] += 1.0
        self.assertAlmostEqual(clock.position_ms(), 5000.0)
        clock.set_speed(0.25)
        now[0] += 4.0
        self.assertAlmostEqual(clock.position_ms(), 6000.0)
        self.assertAlmostEqual(clock.wall_time_of(7000.0), now[0] + 4.0)
        clock.pause()
        now[0] += 10.0
        self.assertAlmostEqual(clock.position_ms(), 6000.0)
        clock.set_position(500.0)
        clock.play()
        now[0] += 0.4
        self.assertAlmostEqual(clock.position_ms(), 600.0)

    def test_speed_is_limited_to_a_quarter_to_two(self):
        clock = player.MasterClock(lambda: 0.0)
        for ok in (0.25, 0.5, 1.0, 1.5, 2.0):
            clock.set_speed(ok)
            self.assertEqual(clock.speed, ok)
        for bad in (0.0, 0.2, 2.01, -1.0, 4.0):
            with self.assertRaises(ValueError):
                clock.set_speed(bad)
        self.assertEqual(clock.speed, 2.0)


class _FakePlane:
    def __init__(self, size):
        self.buffer_size = size


class _FakeFrame:
    def __init__(self, size):
        self.planes = [_FakePlane(size)]


class Cache(unittest.TestCase):
    def test_the_budget_is_in_bytes_and_the_oldest_go_first(self):
        cache = player.FrameCache(budget_bytes=1000)
        for i in range(10):
            cache.put(i, _FakeFrame(300))
        self.assertLessEqual(cache.bytes, 1000)
        self.assertEqual(cache.indexes(), [7, 8, 9], "decoded in order: the pictures nearest to the target stay")
        self.assertIsNotNone(cache.get(7))                     # a use makes a picture young again
        cache.put(10, _FakeFrame(300))
        self.assertEqual(cache.indexes(), [7, 9, 10])
        cache.put(10, _FakeFrame(100))                         # replaced: the size is accounted once
        self.assertEqual(cache.bytes, 700)
        cache.put(11, _FakeFrame(5000))                        # bigger than the budget: it is kept alone, never an endless loop
        self.assertEqual(cache.indexes(), [11])
        cache.clear()
        self.assertEqual((len(cache), cache.bytes), (0, 0))


class PackageRules(unittest.TestCase):
    """The spike stays outside the release and outside the stdlib-only program."""
    OUTSIDE = {"av", "PySide6", "shiboken6"}

    def imports_of(self, path):
        found = []
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, ast.Import):
                found += [(a.name.split(".")[0], node.lineno) for a in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                found.append(((node.module or "").split(".")[0], node.lineno))
        return found

    def test_the_package_imports_only_the_standard_library_gazewake_itself_and_the_three_pinned_packages(self):
        stdlib = sys.stdlib_module_names
        for path in sorted((ROOT / "gazewake_qt").glob("*.py")):
            for name, line in self.imports_of(path):
                self.assertTrue(name in stdlib or name in {"gazewake", "gazewake_qt", "synthetic"} | self.OUTSIDE, f"{path.name}:{line}: {name}")

    def test_the_data_layer_and_the_player_core_do_not_need_qt(self):
        for name in ("data.py", "player.py", "makeclip.py", "scale.py"):
            self.assertFalse({n for n, _ in self.imports_of(ROOT / "gazewake_qt" / name)} & {"PySide6", "shiboken6"}, name)
        self.assertNotIn("numpy", {n for p in (ROOT / "gazewake_qt").glob("*.py") for n, _ in self.imports_of(p)})
        self.assertNotIn("PIL", {n for p in (ROOT / "gazewake_qt").glob("*.py") for n, _ in self.imports_of(p)})

    def test_the_theme_and_the_self_test_import_qt_only_when_called(self):
        for name in ("theme.py", "selftest.py"):
            tree = ast.parse((ROOT / "gazewake_qt" / name).read_bytes())
            top = {a.name.split(".")[0] for n in tree.body if isinstance(n, ast.Import) for a in n.names}
            top |= {(n.module or "").split(".")[0] for n in tree.body if isinstance(n, ast.ImportFrom) and not n.level}
            self.assertFalse(top & {"PySide6", "shiboken6", "av"}, name)

    def test_nothing_in_the_program_imports_the_spike_and_the_stdlib_guard_still_holds(self):
        for path in sorted((ROOT / "gazewake").rglob("*.py")):
            self.assertFalse({n for n, _ in self.imports_of(path)} & ({"gazewake_qt"} | self.OUTSIDE), path.name)
        import test_stdlib_guard
        self.assertEqual([str(h) for h in test_stdlib_guard.scan(ROOT)], [])

    def test_the_release_zip_does_not_hold_the_spike(self):
        sys.path.insert(0, str(ROOT / "tools"))
        try:
            import make_release
        finally:
            sys.path.remove(str(ROOT / "tools"))
        files, _ = make_release.collect(ROOT)
        self.assertEqual([n for n in files if "qt" in n.lower().split("/")[0] or n.startswith("tests/")], [])
        self.assertTrue(all(n.startswith(("gazewake/", "docs/")) or "/" not in n for n in files))

    def test_requirements_are_pinned_exactly_and_the_folder_holds_only_text(self):
        lines = [x.strip() for x in (ROOT / "gazewake_qt" / "requirements-qt.txt").read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]
        self.assertTrue(lines)
        for line in lines:
            self.assertRegex(line, r"^[A-Za-z0-9_.-]+==\d+(\.\d+)+$")
        names = {l.split("==")[0].lower() for l in lines}                    # changed on purpose (track B): the two parts of PySide6 that are used, not the meta package
        self.assertTrue(names >= {"pyside6_essentials", "pyside6_addons", "shiboken6", "av"}, names)
        self.assertNotIn("pyside6", names)
        for path in (ROOT / "gazewake_qt").rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                self.assertIn(path.suffix, {".py", ".txt"}, path.name)
                self.assertLess(path.stat().st_size, 200_000, path.name)


# ------------------------------------------------------------------------------------------------------------------------------ PyAV needed
def reference_digests(path):
    """One plain sequential decode of the clip (no seeking, no player): the hash of every picture in presentation order, and the key frame numbers."""
    import av
    container = av.open(str(path))
    stream = container.streams.video[0]
    digests, keys = [], []
    for i, frame in enumerate(container.decode(stream)):
        if frame.key_frame:
            keys.append(i)
        digests.append(player.Frame(i, 0.0, frame.reformat(format="rgb24")).digest())
    container.close()
    return digests, keys


def picture_number(frame):
    from gazewake_qt import makeclip
    return makeclip.picture_number(frame.view(), frame.stride, frame.width)


def square_colour(number):
    """Where makeclip draws its square in picture `number` (its middle) and in what colour: red, green, blue."""
    side = max(16, min(SIZE) // 8)
    x, y = (number * 7) % (SIZE[0] - side) + side // 2, (number * 5) % (SIZE[1] - side) + side // 2
    return (x, y), ((number * 37) % 256, (number * 91) % 256, (number * 53) % 256)


def expected_index(table, ms):
    hits = [i for i, t in enumerate(table) if t <= ms + 1e-6]
    return hits[-1] if hits else 0


@unittest.skipUnless(HAVE_AV, "PyAV (av) is not installed")
class FrameAccuracy(unittest.TestCase):
    """Every picture the player delivers is the picture of the number the frame table says: the hash equals that of the sequentially decoded picture."""

    @classmethod
    def setUpClass(cls):
        cls.pts = STATE["pts"]
        cls.ref, cls.keys = reference_digests(STATE["clip"])

    def setUp(self):
        self.core = player.PlayerCore(STATE["clip"], self.pts)
        self.addCleanup(self.core.close)

    def check(self, frame, index):
        self.assertEqual(frame.index, index)
        self.assertEqual(frame.digest(), self.ref[index], f"picture {index}")
        # ground truth that does not depend on the decoder's order: the number that the generator wrote into the picture itself
        self.assertEqual(picture_number(frame), index, f"the number written in picture {index}")

    def test_the_reference_is_usable(self):
        self.assertEqual(len(self.ref), N_FRAMES)
        self.assertEqual(len(set(self.ref)), N_FRAMES, "all pictures differ, so a hash tells every picture apart")
        self.assertEqual(self.keys, list(range(0, N_FRAMES, GOP)), "a key frame every GOP pictures; the pictures after a B-frame stream's key frame are reordered")

    def test_opening_finds_the_stream_as_the_table_says(self):
        self.assertEqual((self.core.width, self.core.height), SIZE)
        self.assertEqual(self.core.n_frames, N_FRAMES)
        self.assertEqual(self.core.pts_offset_ticks, 0)
        self.assertEqual(self.core.index, 0)

    def test_every_picture_in_order_and_then_in_reverse(self):
        for i in range(N_FRAMES):
            self.check(self.core.seek_to_frame(i), i)
        for i in reversed(range(N_FRAMES)):
            self.check(self.core.seek_to_frame(i), i)
        self.assertEqual(self.core.stats.unmatched, 0)

    def test_random_seeks_to_frames_forward_and_backward_and_around_key_frames(self):
        rng = random.Random(7)
        targets = [0, N_FRAMES - 1]
        for k in self.keys:
            targets += [i for i in (k - 1, k, k + 1) if 0 <= i < N_FRAMES]
        targets += [rng.randrange(N_FRAMES) for _ in range(120)]
        rng.shuffle(targets)
        directions = {"forward": 0, "backward": 0}
        previous = 0
        for i in targets:
            directions["forward" if i > previous else "backward"] += i != previous
            previous = i
            self.check(self.core.seek_to_frame(i), i)
        self.assertGreater(min(directions.values()), 20, directions)

    def test_random_seeks_to_times_use_the_latest_frame_not_after_the_time(self):
        rng = random.Random(8)
        times = [-10.0, 0.0, self.pts[-1], self.pts[-1] + 500.0, self.pts[1] - 0.001, self.pts[1], self.pts[1] + 0.001]
        for k in self.keys:
            times += [self.pts[k] - 16.0, self.pts[k] - 0.001, self.pts[k], self.pts[k] + 0.001, self.pts[k] + 16.0]
        times += [rng.uniform(-20.0, self.pts[-1] + 50.0) for _ in range(100)]
        rng.shuffle(times)
        for ms in times:
            want = expected_index(self.pts, ms)
            self.check(self.core.seek_to_time(ms), want)

    def test_without_a_cache_every_picture_is_still_right(self):
        core = player.PlayerCore(STATE["clip"], self.pts, cache_bytes=1)
        self.addCleanup(core.close)
        rng = random.Random(9)
        for i in [0, N_FRAMES - 1, GOP - 1, GOP, GOP + 1, 3 * GOP - 1] + [rng.randrange(N_FRAMES) for _ in range(40)]:
            self.check(core.seek_to_frame(i), i)
        self.assertLessEqual(len(core.cache), 40, "the cache stayed tiny")

    def test_step_chains_land_on_consecutive_pictures_across_key_frames(self):
        begin = GOP - 15
        self.core.seek_to_frame(begin)
        previous = begin
        for _ in range(60):
            frame = self.core.step(+1)
            self.check(frame, previous + 1)
            previous = frame.index
        self.assertGreater(previous, 2 * GOP, "the chain crossed two key frames")
        for _ in range(60):
            frame = self.core.step(-1)
            self.check(frame, previous - 1)
            previous = frame.index
        self.assertEqual(previous, begin)

    def test_stepping_back_through_a_decoded_group_comes_from_the_cache(self):
        self.core.seek_to_frame(2 * GOP + 12)
        before = (self.core.stats.decoded, self.core.stats.seeks)
        for i in range(2 * GOP + 11, 2 * GOP - 1, -1):
            self.check(self.core.step(-1), i)
        self.assertEqual((self.core.stats.decoded, self.core.stats.seeks), before, "nothing was decoded again")
        self.check(self.core.step(-1), 2 * GOP - 1)           # the group before: decoded once, then kept
        decoded = self.core.stats.decoded
        for i in range(2 * GOP - 2, GOP - 1, -1):
            self.check(self.core.step(-1), i)
        self.assertEqual(self.core.stats.decoded, decoded)

    def test_a_chain_of_steps_back_through_the_whole_clip_even_with_a_small_cache(self):
        core = player.PlayerCore(STATE["clip"], self.pts, cache_bytes=4 * 1024 * 1024)       # holds only a few pictures
        self.addCleanup(core.close)
        core.seek_to_frame(N_FRAMES - 1)
        previous = N_FRAMES - 1
        for _ in range(N_FRAMES - 1):
            frame = core.step(-1)
            self.check(frame, previous - 1)
            previous = frame.index
        self.assertEqual(previous, 0)

    def test_the_picture_comes_from_the_zip_member_and_equals_the_picture_from_the_file(self):
        rec = data.load(STATE["video"]["path"])
        self.assertEqual(rec.n_frames, N_FRAMES)
        core = player.PlayerCore(rec.video, rec.frame_ms)
        self.addCleanup(core.close)
        path = Path(STATE["video"]["path"])
        before = (sha256(path), path.stat().st_mtime_ns, sorted(os.listdir(path.parent)))
        rng = random.Random(10)
        for i in [0, N_FRAMES - 1, GOP, GOP - 1] + [rng.randrange(N_FRAMES) for _ in range(30)]:
            self.check(core.seek_to_frame(i), i)
        self.assertEqual((sha256(path), path.stat().st_mtime_ns, sorted(os.listdir(path.parent))), before, "the zip is untouched and nothing was extracted")

    def test_the_key_frames_come_from_the_index_of_the_file(self):
        self.assertEqual(self.core.key_frames, list(range(0, N_FRAMES, GOP)))

    def test_a_cold_seek_decodes_only_from_the_key_frame_before_the_target(self):
        """Regression: in a stream with B-frames a seek to the decode time stamp of a key frame landed one group too early and decoded a whole extra group."""
        for target in (GOP + 12, 3 * GOP + 20, 4 * GOP + 1, 5 * GOP - 1, 2 * GOP, GOP - 1, 5):
            self.core.seek_to_frame(N_FRAMES - 1)
            self.core.cache.clear()
            self.core._rgb_cache = None
            before, retries = self.core.stats.decoded, self.core.stats.retries
            self.check(self.core.seek_to_frame(target), target)
            self.assertEqual(self.core.stats.decoded - before, target % GOP + 1, f"target {target}")
            self.assertEqual(self.core.stats.retries, retries)

    def test_without_the_index_the_seek_still_finds_the_last_pictures_of_a_group(self):
        """The fallback: key frames unknown, so the seek goes to the picture's own time, may land on the NEXT key frame and must go back."""
        core = player.PlayerCore(STATE["clip"], self.pts)
        self.addCleanup(core.close)
        core._key_idx.clear()
        core._learn_key = lambda *args: None                     # and nothing is learned either: every seek takes the fallback
        for target in (GOP - 1, GOP - 2, GOP - 3, GOP, GOP + 1, 3 * GOP - 1, 3 * GOP - 2, 2 * GOP - 3, N_FRAMES - 1, 7, 0, 3 * GOP - 1):
            self.check(core.seek_to_frame(N_FRAMES - 1), N_FRAMES - 1)
            core.cache.clear()
            core._rgb_cache = None
            self.check(core.seek_to_frame(target), target)

    def test_the_pixels_are_in_red_green_blue_order(self):
        frame = self.core.seek_to_frame(61)
        (x, y), want = square_colour(61)
        off = y * frame.stride + x * 3
        got = tuple(frame.view()[off:off + 3])
        for g, w in zip(got, want):
            self.assertAlmostEqual(g, w, delta=16, msg=f"{got} against {want}")
        self.assertGreater(abs(want[0] - want[2]), 30, "the colour of this picture tells red from blue")

    def test_a_frame_beyond_the_range_is_clamped_not_an_error(self):
        self.check(self.core.seek_to_frame(10 ** 6), N_FRAMES - 1)
        self.check(self.core.seek_to_frame(-5), 0)
        self.check(self.core.step(-1), 0)

    def test_rgb_pixels_have_the_size_and_the_stride_of_the_picture(self):
        frame = self.core.seek_to_frame(3)
        self.assertEqual((frame.width, frame.height), SIZE)
        self.assertGreaterEqual(frame.stride, SIZE[0] * 3)
        self.assertEqual(len(frame.packed()), SIZE[0] * SIZE[1] * 3)
        self.assertEqual(frame.view().nbytes, frame.stride * SIZE[1])

    def test_a_table_that_starts_at_another_time_is_matched_through_the_first_picture(self):
        shifted = [t + 7.123 for t in self.pts]                 # the whole table is later than the video: the first picture decides the offset
        core = player.PlayerCore(STATE["clip"], shifted)
        self.addCleanup(core.close)
        self.assertNotEqual(core.pts_offset_ticks, 0)
        self.check(core.seek_to_frame(40), 40)
        self.check(core.seek_to_frame(3), 3)

    def test_a_table_that_does_not_belong_to_the_video_is_an_error_with_a_sentence(self):
        pts = self.pts                                          # every second frame is almost half a frame later than its picture: more than the match allows
        table = [t + (0.45 * (pts[i + 1] - t) if i % 2 and i + 1 < len(pts) else 0.0) for i, t in enumerate(pts)]
        core = player.PlayerCore(STATE["clip"], table)
        self.addCleanup(core.close)
        with self.assertRaises(player.FrameError) as ctx:
            core.seek_to_frame(101)
        self.assertTrue(str(ctx.exception).endswith("."), str(ctx.exception))
        self.assertGreater(core.stats.unmatched, 0)


@unittest.skipUnless(HAVE_AV, "PyAV (av) is not installed")
class TimeContract(unittest.TestCase):
    """The real frame table is made from nanosecond stamps and agrees with the video's media time only to within about 5 microseconds (docs/ARCHITECTURE.md);
    a camera may write its video track with a fine time base (one tick = one microsecond). Pictures must still be matched to the right frame."""

    @classmethod
    def setUpClass(cls):
        from gazewake_qt import makeclip
        cls.fine_pts = makeclip.irregular_times(72, 5, time_base_den=1_000_000)
        cls.fine_clip = Path(STATE["tmp"].name) / "fine.mp4"
        makeclip.make_clip(cls.fine_clip, cls.fine_pts, width=160, height=120, gop=12, b_frames=2, bitrate=500_000, noise_rows=20, time_base_den=1_000_000)
        cls.fine_ref, _ = reference_digests(cls.fine_clip)
        cls.ref, _ = reference_digests(STATE["clip"])

    def run_all(self, clip, table, ref, width):
        core = player.PlayerCore(clip, table)
        self.addCleanup(core.close)
        order = list(range(len(table)))
        random.Random(3).shuffle(order)
        for i in order + list(reversed(range(len(table)))):
            frame = core.seek_to_frame(i)
            self.assertEqual(frame.index, i)
            self.assertEqual(frame.digest(), ref[i], f"picture {i}")
            from gazewake_qt import makeclip
            self.assertEqual(makeclip.picture_number(frame.view(), frame.stride, width), i)
        for ms in (table[5] + 0.002, table[5] - 0.002, table[-1] + 3.0, -1.0, table[len(table) // 2]):
            want = expected_index(table, ms)
            self.assertEqual(core.seek_to_time(ms).index, want)
        self.assertEqual(core.stats.unmatched, 0, "every decoded picture was matched to a frame of the table")
        return core

    def test_a_table_that_is_off_by_microseconds_matches_on_the_coarse_time_base(self):
        rng = random.Random(21)
        table = [t + rng.uniform(-0.005, 0.005) for t in STATE["pts"]]
        table[0] = 0.0 + abs(table[0])
        self.run_all(STATE["clip"], table, self.ref, SIZE[0])

    def test_a_fine_time_base_with_an_exact_table(self):
        core = self.run_all(self.fine_clip, self.fine_pts, self.fine_ref, 160)
        self.assertEqual(core.pts_offset_ticks, 0)

    def test_a_fine_time_base_with_a_table_that_is_off_by_up_to_five_microseconds(self):
        rng = random.Random(22)
        table = [t + rng.uniform(-0.005, 0.005) for t in self.fine_pts]         # 5 microseconds = 5 ticks: more than the one tick a naive match allows
        table[0] = 0.0 + abs(table[0])
        core = self.run_all(self.fine_clip, table, self.fine_ref, 160)
        self.assertEqual(core.pts_offset_ticks, 0, "a few ticks at the first picture are jitter, not an offset")

    def test_a_table_late_by_whole_milliseconds_is_still_an_offset(self):
        core = player.PlayerCore(self.fine_clip, [t + 12.5 for t in self.fine_pts])
        self.addCleanup(core.close)
        self.assertNotEqual(core.pts_offset_ticks, 0)
        self.assertEqual(core.seek_to_frame(30).digest(), self.fine_ref[30])


@unittest.skipUnless(HAVE_AV, "PyAV (av) is not installed")
class MasterClockPlayback(unittest.TestCase):
    """The picture that is shown is the one the clock says, however late the consumer is (never previous + 1)."""

    def setUp(self):
        self.now = [1000.0]
        self.pts = STATE["pts"]
        self.core = player.PlayerCore(STATE["clip"], self.pts, clock=lambda: self.now[0])
        self.addCleanup(self.core.close)

    def advance(self, seconds):
        self.now[0] += seconds

    def test_a_stalled_consumer_gets_the_picture_of_the_clock_and_the_skips_are_counted(self):
        self.core.play()
        self.assertIsNone(self.core.poll(), "nothing is due yet")
        self.advance(1.0)                                      # the consumer did not look for a whole second
        frame = self.core.poll()
        want = expected_index(self.pts, 1000.0)
        self.assertEqual(frame.index, want)
        self.assertGreater(want, 10)
        self.assertEqual(self.core.stats.skipped, want - 1, "the pictures between were passed over, and counted")
        self.assertEqual(self.core.stats.delivered, 1)
        self.assertIsNone(self.core.poll())
        self.advance(0.25)
        self.assertEqual(self.core.poll().index, expected_index(self.pts, 1250.0))

    def test_speed_changes_and_pause_keep_the_clock_exact(self):
        self.core.set_speed(2.0)
        self.core.play()
        self.advance(0.5)
        self.assertEqual(self.core.poll().index, expected_index(self.pts, 1000.0))
        self.core.set_speed(0.25)
        self.advance(2.0)
        self.assertEqual(self.core.poll().index, expected_index(self.pts, 1500.0))
        self.core.pause()
        shown = self.core.index
        self.advance(5.0)
        self.assertIsNone(self.core.poll())
        self.assertEqual(self.core.index, shown)
        self.core.seek_to_time(300.0)
        self.core.play()
        self.advance(0.4)                                      # a quarter of the speed: 100 ms of the video
        self.assertEqual(self.core.poll().index, expected_index(self.pts, 400.0))

    def test_next_due_in_counts_to_the_next_picture_on_the_wall_clock(self):
        self.assertIsNone(self.core.next_due_in())
        self.core.play()
        self.assertAlmostEqual(self.core.next_due_in(), self.pts[1] / 1000.0)
        self.core.set_speed(2.0)
        self.assertAlmostEqual(self.core.next_due_in(), self.pts[1] / 2000.0)
        self.advance(1.0)
        self.assertEqual(self.core.next_due_in(), 0.0, "overdue")

    def test_seeking_while_playing_goes_on_from_the_new_place(self):
        self.core.play()
        self.advance(0.2)
        self.core.poll()
        self.core.seek_to_frame(100)
        self.advance(0.1)
        self.assertEqual(self.core.poll().index, expected_index(self.pts, self.pts[100] + 100.0))

    def test_the_end_pauses_after_the_last_picture_and_play_starts_again(self):
        self.core.seek_to_frame(N_FRAMES - 3)
        self.core.play()
        self.advance(60.0)
        self.assertEqual(self.core.poll().index, N_FRAMES - 1, "the last picture is shown even if the player was late")
        self.assertIsNone(self.core.poll())
        self.assertFalse(self.core.playing)
        self.assertTrue(self.core.ended)
        self.core.play()
        self.assertTrue(self.core.playing)
        self.advance(0.05)
        self.assertEqual(self.core.poll().index, expected_index(self.pts, 50.0))

    def test_a_loop_wraps_to_the_first_picture(self):
        self.core.loop = True
        self.core.seek_to_frame(N_FRAMES - 2)
        self.core.play()
        self.advance(60.0)
        self.assertEqual(self.core.poll().index, N_FRAMES - 1)
        frame = self.core.poll()
        self.assertEqual(frame.index, 0)
        self.assertTrue(self.core.playing)

    def test_stepping_pauses(self):
        self.core.play()
        self.core.step(+1)
        self.assertFalse(self.core.playing)


@unittest.skipUnless(HAVE_AV, "PyAV (av) is not installed")
class RealTimePlayback(unittest.TestCase):
    """The worker thread on the real clock. The checks are about order and the link to the clock, not about milliseconds (the PC may be busy). The test waits on
    events that the callbacks set (with a timeout that only bounds a failure); nothing sleeps."""

    def test_pictures_come_in_order_and_stay_close_to_the_clock(self):
        import threading
        pts = STATE["pts"]
        core = player.PlayerCore(STATE["clip"], pts)
        rows, states = [], []
        enough, at_forty, paused = threading.Event(), threading.Event(), threading.Event()

        def on_frame(frame):
            rows.append((frame.index, core.clock.position_ms(), frame.time_ms, core.playing))
            if sum(1 for r in rows if r[3]) >= 21:
                enough.set()
            if frame.index == 40 and not core.playing:
                at_forty.set()

        def on_state(playing):
            states.append(playing)
            if not playing:
                paused.set()
        thread = player.PlayerThread(core, on_frame, on_state=on_state)
        core.set_speed(2.0)
        thread.play()
        self.assertTrue(enough.wait(15.0), "21 pictures while playing at double speed")
        thread.pause()
        self.assertTrue(paused.wait(15.0))
        thread.seek_to_frame(40)
        self.assertTrue(at_forty.wait(15.0))
        thread.close()
        self.assertFalse(thread._thread.is_alive())
        played = [r for r in rows if r[3]]                       # the pictures delivered while playing (not the one a pause or a seek sends)
        self.assertGreater(len(played), 20, "pictures were due while playing at double speed")
        indexes = [r[0] for r in played]
        self.assertEqual(indexes, sorted(set(indexes)), "increasing, none twice")
        behind = [expected_index(pts, r[1]) - r[0] for r in played]
        self.assertLessEqual(sorted(behind)[len(behind) // 2], 1, "the middle picture is at most one frame behind the clock")
        self.assertEqual(states[:2], [True, False])
        self.assertEqual(rows[-1][0], 40, "the seek made after the pause came last")

    def test_seeks_that_a_later_seek_makes_useless_are_dropped(self):
        core = player.PlayerCore(STATE["clip"], STATE["pts"])
        got = []
        gate = __import__("threading").Event()

        first, last = __import__("threading").Event(), __import__("threading").Event()

        def on_frame(frame):
            got.append(frame.index)
            if frame.index == 5:
                first.set()
            if frame.index == 60:
                last.set()
            gate.wait(10.0)
        thread = player.PlayerThread(core, on_frame)
        thread.seek_to_frame(5)
        self.assertTrue(first.wait(15.0))
        for i in (20, 30, 40, 50, 60):                          # queued while the worker is held in the callback
            thread.seek_to_frame(i)
        gate.set()
        self.assertTrue(last.wait(15.0))
        thread.close()
        self.assertEqual(got[0], 5)
        self.assertEqual(got[-1], 60)
        self.assertLessEqual(len(got), 3, got)

    def test_a_picture_that_cannot_be_found_is_reported_and_the_thread_goes_on(self):
        core = player.PlayerCore(STATE["clip"], STATE["pts"])
        import threading
        errors, got = [], []
        error_seen, eight_seen = threading.Event(), threading.Event()

        def on_frame(frame):
            got.append(frame.index)
            if frame.index == 8:
                eight_seen.set()

        def on_error(error):
            errors.append(error)
            error_seen.set()
        thread = player.PlayerThread(core, on_frame, on_error=on_error)
        original = core._decoded

        def broken(index):
            if index == 7:
                raise player.FrameError("Picture 7 could not be found.")
            return original(index)
        core._decoded = broken
        thread.seek_to_frame(7)
        self.assertTrue(error_seen.wait(15.0))
        thread.seek_to_frame(8)
        self.assertTrue(eight_seen.wait(15.0))
        thread.close()
        self.assertEqual([str(e) for e in errors], ["Picture 7 could not be found."])
        self.assertEqual(got, [8])


# ------------------------------------------------------------------------------------------------------------------------------ PyAV and PySide6 needed
@unittest.skipUnless(HAVE_AV and HAVE_QT, "PyAV (av) and PySide6 are needed")
class QtWrapper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()
        cls.ref, cls.keys = reference_digests(STATE["clip"])

    def setUp(self):
        from gazewake_qt.player_qt import QtPlayer
        self.pts = STATE["pts"]
        self.qp = QtPlayer(player.PlayerCore(STATE["clip"], self.pts))
        self.addCleanup(self.qp.close)
        self.got, self.states, self.errors, self.ends = [], [], [], []
        self.qp.frameReady.connect(lambda i, img, t: self.got.append((i, img, t)))
        self.qp.playingChanged.connect(self.states.append)
        self.qp.errorOccurred.connect(self.errors.append)
        self.qp.finished.connect(lambda: self.ends.append(True))

    def wait(self, condition, seconds=5.0):
        from qt_long_helpers import wait_until
        return wait_until(self.app, condition, seconds)

    @staticmethod
    def image_digest(img):
        """The hash of the QImage's pixels, row by row without padding (the same function as Frame.digest)."""
        h, row = hashlib.sha1(usedforsecurity=False), img.width() * 3
        bits = memoryview(img.constBits())
        for y in range(img.height()):
            h.update(bits[y * img.bytesPerLine():y * img.bytesPerLine() + row])
        return h.hexdigest()

    def test_a_seek_emits_the_picture_as_a_qimage_with_the_exact_pixels(self):
        from PySide6.QtGui import QImage
        self.qp.seekToFrame(61)
        self.assertTrue(self.wait(lambda: len(self.got) >= 1))
        index, img, ms = self.got[-1]
        self.assertEqual(index, 61)
        self.assertAlmostEqual(ms, self.pts[61])
        self.assertIsInstance(img, QImage)
        self.assertEqual((img.width(), img.height(), img.format()), (SIZE[0], SIZE[1], QImage.Format.Format_RGB888))
        self.assertEqual(self.image_digest(img), self.ref[61])
        (x, y), want = square_colour(61)
        colour = img.pixelColor(x, y)
        for got, expected in zip((colour.red(), colour.green(), colour.blue()), want):
            self.assertAlmostEqual(got, expected, delta=16)
        self.assertEqual(self.qp.frameCount, N_FRAMES)

    def test_steps_seeks_and_the_signals_of_a_play_and_a_pause(self):
        self.qp.seekToFrame(30)
        self.qp.step(-1)
        self.qp.step(-1)
        self.assertTrue(self.wait(lambda: self.got and self.got[-1][0] == 28))
        self.qp.seekToTime(self.pts[90] + 0.5)
        self.assertTrue(self.wait(lambda: self.got[-1][0] == 90))
        self.assertEqual(self.image_digest(self.got[-1][1]), self.ref[90])
        self.qp.setSpeed(2.0)
        before = len(self.got)
        self.qp.play()
        self.assertTrue(self.wait(lambda: len(self.got) >= before + 8))
        self.qp.pause()
        self.assertTrue(self.wait(lambda: self.states[-1:] == [False]))
        self.assertEqual(self.states, [True, False])
        before = len(self.got)
        self.qp.refresh()                                                      # a fence: the worker answers commands in order, so what was still on its way came first
        self.assertTrue(self.wait(lambda: len(self.got) > before))
        shown = self.got[-1][0]
        before = len(self.got)
        self.qp.refresh()
        self.assertTrue(self.wait(lambda: len(self.got) > before))
        self.assertEqual(self.got[-1][0], shown, "nothing but the fence's own picture arrives after the pause")
        played = [g[0] for g in self.got[before:]]
        self.assertEqual(played, sorted(played))
        for index, img, ms in self.got[before:]:
            self.assertEqual(self.image_digest(img), self.ref[index])
        self.assertEqual(self.errors, [])

    def test_playing_to_the_end_says_finished_and_close_stops_the_thread(self):
        self.qp.seekToFrame(N_FRAMES - 6)
        self.qp.play()
        self.assertTrue(self.wait(lambda: bool(self.ends)))
        self.assertEqual(self.got[-1][0], N_FRAMES - 1)
        self.qp.close()
        self.assertFalse(self.qp._thread._thread.is_alive())

    def test_no_numpy_and_no_pillow_were_needed(self):
        self.assertNotIn("numpy", sys.modules)
        self.assertNotIn("PIL", sys.modules)

    def test_a_player_can_be_made_from_a_recording(self):
        from gazewake_qt.player_qt import QtPlayer
        rec = data.load(STATE["video"]["path"])
        qp = QtPlayer.from_recording(rec)
        self.addCleanup(qp.close)
        got = []
        qp.frameReady.connect(lambda i, img, t: got.append((i, t)))
        qp.seekToFrame(12)
        self.assertTrue(self.wait(lambda: bool(got)))
        self.assertEqual(got[-1][0], 12)
        self.assertAlmostEqual(got[-1][1], float(rec.frame_ms[12]), places=6)


# ------------------------------------------------------------------------------------------------------------------------------ the look: standard library only
class DesignTokens(unittest.TestCase):
    """The two themes: built from the logo's blue and orange, three surface steps, readable (contrast ratios are asserted, not judged by eye)."""

    def themes(self):
        return (theme.LIGHT, theme.DARK)

    def test_the_spacing_radius_and_font_scales(self):
        self.assertEqual(theme.SPACING, (4, 8, 12, 16))
        self.assertEqual(sorted(theme.RADIUS), ["l", "m", "s"])
        self.assertLess(theme.FONT_PX["caption"], theme.FONT_PX["small"])
        self.assertLess(theme.FONT_PX["small"], theme.FONT_PX["body"])
        self.assertLess(theme.FONT_PX["body"], theme.FONT_PX["title"])

    def test_three_surface_steps_in_every_theme_and_none_of_them_black_or_plain_grey(self):
        for t in self.themes():
            self.assertEqual(len({t.window, t.panel, t.raised}), 3, t.name)
            lum = [theme.relative_luminance(c) for c in (t.window, t.panel, t.raised)]
            if t.dark:
                self.assertTrue(lum[0] < lum[1] < lum[2], t.name)              # window < panel < raised
                for c in (t.window, t.panel, t.raised, t.sunken, t.video_bg):
                    self.assertNotEqual(c, "#000000")
            else:
                self.assertNotEqual(t.window, "#ffffff")                        # soft cool grey windows with white cards
                self.assertLess(lum[0], theme.relative_luminance(t.panel))
            for c in (t.window, t.panel, t.raised, t.sunken, t.titlebar, t.border):
                r, g, b = theme._rgb(c)
                self.assertTrue(b >= r and b >= g, f"{t.name} {c} is blue-tinted, not neutral grey")
            self.assertGreaterEqual(max(theme._rgb(t.window)) - min(theme._rgb(t.window)), 12, f"{t.name} window is not plain grey")

    def test_one_accent_taken_from_the_logo_in_both_themes(self):
        logo = (ROOT / "assets" / "logo.svg").read_text(encoding="utf-8").lower()
        self.assertIn("#ff7a2f", logo)
        self.assertIn("#3ccad6", logo)
        for t in self.themes():
            self.assertEqual(t.accent, "#ff7a2f", t.name)
        self.assertEqual(theme.DARK.gaze_trail, "#3ccad6")                          # the wake of the logo

    def test_text_and_controls_are_readable(self):
        ratio = theme.contrast_ratio
        for t in self.themes():
            for bg in (t.window, t.panel, t.raised, t.sunken, t.titlebar, t.hover, t.selection):
                self.assertGreaterEqual(ratio(t.text, bg), 7.0, f"{t.name} text on {bg}")
            for bg in (t.window, t.panel, t.raised, t.titlebar):
                self.assertGreaterEqual(ratio(t.text_dim, bg), 4.5, f"{t.name} dim text on {bg}")
            self.assertGreaterEqual(ratio(t.text_faint, t.panel), 3.0, t.name)         # hints and disabled things: 3 is the rule for graphics and large text
            for fill in (t.accent, t.accent_hover, t.accent_pressed):
                self.assertGreaterEqual(ratio(t.on_accent, fill), 4.5, f"{t.name} text on accent {fill}")
            for bg in (t.window, t.panel, t.raised):
                self.assertGreaterEqual(ratio(t.accent_text, bg), 4.5, f"{t.name} accent text on {bg}")
            self.assertGreaterEqual(ratio(t.playhead, t.panel), 3.0, t.name)
            self.assertGreaterEqual(ratio(t.on_accent, t.playhead), 4.5, f"{t.name} time on the playhead flag")

    def test_data_colours_stand_out_from_the_track_background_and_from_each_other(self):
        for t in self.themes():
            for c in list(t.series) + [t.lane_fixation, t.lane_saccade, t.lane_blink]:
                self.assertGreaterEqual(theme.contrast_ratio(c, t.sunken), 3.0, f"{t.name} {c}")
            self.assertEqual(len(set(t.series)), len(t.series))
            self.assertEqual(len({t.lane_fixation, t.lane_saccade, t.lane_blink}), 3)
            self.assertNotIn(t.accent, t.series)                                    # data colours are never the accent
        self.assertGreaterEqual(theme.contrast_ratio(theme.DARK.gaze_trail, theme.DARK.video_bg), 4.5)

    def test_contrast_ratio_basics(self):
        self.assertAlmostEqual(theme.contrast_ratio("#000000", "#ffffff"), 21.0, places=6)
        self.assertAlmostEqual(theme.contrast_ratio("#777777", "#777777"), 1.0, places=6)
        self.assertEqual(theme.mix("#000000", "#ffffff", 0.5), "#808080")
        self.assertEqual(theme.with_alpha("#ff0000", 0.5), (255, 0, 0, 128))

    def test_the_style_sheet_covers_the_widgets_and_uses_the_tokens(self):
        sheets = {t.name: theme.build_stylesheet(t) for t in self.themes()}
        self.assertNotEqual(sheets["light"], sheets["dark"])
        for t in self.themes():
            qss = sheets[t.name]
            self.assertEqual(qss.count("{"), qss.count("}"), t.name)
            for part in ("QPushButton", "QToolButton", "QTabBar::tab", "QScrollBar", "QSlider", "QToolTip", "QMenu", "QMenuBar", "QMainWindow::separator", "QDockWidget",
                         "QWidget#DockTitle", "QStatusBar", "QSplitter::handle", "QToolBar"):
                self.assertIn(part, qss, f"{t.name}: no rule for {part}")
            for colour in (t.window, t.panel, t.raised, t.border, t.text, t.text_dim, t.accent, t.on_accent):
                self.assertIn(colour, qss, f"{t.name}: {colour} not used")
            self.assertNotIn("None", qss)
            self.assertNotIn("url(", qss)                                           # no image files: the look is colours and drawn icons only

    def test_follow_the_system_picks_light_where_the_platform_cannot_tell(self):
        self.assertEqual(theme.resolve("light", True), "light")
        self.assertEqual(theme.resolve("dark", False), "dark")
        self.assertEqual(theme.resolve("system", True), "dark")
        self.assertEqual(theme.resolve("system", False), "light")
        self.assertEqual(theme.resolve("system", None), "light")
        with self.assertRaises(ValueError):
            theme.resolve("sepia", False)
        with self.assertRaises(ValueError):
            theme.tokens_for("system")
        self.assertEqual(theme.THEME_CHOICES, ("light", "dark", "system"))

    def test_the_font_is_the_systems_when_installed_else_the_first_known_one(self):
        self.assertEqual(theme.choose_font_family(["Arial", "Segoe UI"], "segoe ui"), "Segoe UI")
        self.assertEqual(theme.choose_font_family(["Arial", "DejaVu Sans"], "Sans Serif"), "DejaVu Sans")
        self.assertEqual(theme.choose_font_family([], "Sans Serif"), "Sans Serif")

    def test_current_tokens_can_be_switched(self):
        old = theme.current()
        try:
            theme.set_current(theme.LIGHT)
            self.assertIs(theme.current(), theme.LIGHT)
            theme.set_current(theme.DARK)
            self.assertIs(theme.current(), theme.DARK)
        finally:
            theme.set_current(old)


class TimelineNumbers(unittest.TestCase):
    """The decimation, ticks, zoom and pan behind the timeline."""

    @staticmethod
    def arr(values):
        import array
        return array.array("d", values)

    def test_nan_and_infinity_are_dropped_and_the_range_ignores_one_spike(self):
        n = 1000
        v = [math.sin(i / 20.0) for i in range(n)]
        v[10], v[500] = math.nan, math.inf
        v[700] = 50.0                                                           # one spike
        td = scale.TrackData("s", "Sig", "u", "g", self.arr(i * 5.0 for i in range(n)), self.arr(v))
        self.assertEqual(len(td), n - 2)
        self.assertTrue(all(x == x for x in td.v))
        self.assertLess(td.hi, 5.0)                                             # the 99th percentile, not the spike
        self.assertLess(td.lo, -0.9)
        self.assertAlmostEqual(td.gap_ms, 20.0)                                 # four times the usual spacing breaks a line
        self.assertIsNone(td.value_at(-1.0))
        self.assertEqual(td.value_at(25.0), td.v[list(td.t).index(25.0)])

    def test_column_minmax_matches_brute_force_and_leaves_gaps_empty(self):
        rng = random.Random(7)
        n = 4000
        t = self.arr(i * 5.0 + (800 if i > 2000 else 0) for i in range(n))      # a gap of 800 ms in the middle
        v = self.arr(rng.uniform(-3, 3) for _ in range(n))
        v0, v1, cols = 1000.0, 15000.0, 100
        got = scale.column_minmax(t, v, v0, v1, cols)
        for c, lo, hi in got:
            a, b = v0 + (v1 - v0) * c / cols, v0 + (v1 - v0) * (c + 1) / cols
            inside = [x for ms, x in zip(t, v) if a <= ms < b or (c == cols - 1 and ms == b)]
            self.assertTrue(inside)
            self.assertEqual((lo, hi), (min(inside), max(inside)))
        covered = {c for c, _, _ in got}
        self.assertEqual(len(covered), len(got))
        self.assertTrue(any(c not in covered for c in range(cols)), "the gap leaves empty columns")
        self.assertEqual(scale.column_minmax(t, v, 1e9, 2e9, 10), [])
        self.assertEqual(scale.column_minmax(t, v, 5.0, 5.0, 10), [])

    def test_visible_points_reach_over_the_edges_and_runs_split_at_gaps(self):
        t = self.arr([0, 10, 20, 30, 40, 50, 60])
        v = self.arr([1, 2, 3, 4, 5, 6, 7])
        ts, vs = scale.visible_points(t, v, 22.0, 42.0)
        self.assertEqual(ts, [20.0, 30.0, 40.0, 50.0])
        self.assertEqual(vs, [3.0, 4.0, 5.0, 6.0])
        self.assertEqual(scale.split_runs([0, 10, 20, 500, 510], 40.0), [(0, 3), (3, 5)])
        self.assertEqual(scale.split_runs([], 40.0), [])

    def test_interval_range_finds_the_bars_that_touch_the_window(self):
        t0, t1 = [0, 100, 200, 300], [50, 150, 250, 350]
        self.assertEqual(scale.interval_range(t0, t1, 120, 210), (1, 3))
        self.assertEqual(scale.interval_range(t0, t1, 60, 90), (1, 1))          # in the gap: none
        self.assertEqual(scale.interval_range(t0, t1, -10, 1000), (0, 4))

    def test_nice_steps_and_time_text(self):
        self.assertEqual(scale.nice_step(89_926, 8), 15_000.0)
        self.assertEqual(scale.nice_step(2_000, 10), 200.0)
        self.assertEqual(scale.nice_step(1e12, 3), 21_600_000.0)
        self.assertEqual(scale.format_time(0), "0:00.000")
        self.assertEqual(scale.format_time(61_234.5), "1:01.235")
        self.assertEqual(scale.format_time(59_999.6), "1:00.000")
        self.assertEqual(scale.format_time(3_723_000, 0), "1:02:03")
        self.assertEqual(scale.format_time(-1500, 1), "-0:01.5")
        self.assertEqual(scale.format_time(5_432, 2), "0:05.43")

    def test_zoom_keeps_the_time_under_the_pointer_and_stays_inside(self):
        lo, hi = 0.0, 90_000.0
        v0, v1 = scale.zoom_about(0.0, 90_000.0, 30_000.0, 0.5, lo, hi)
        self.assertAlmostEqual(v1 - v0, 45_000.0)
        self.assertAlmostEqual((30_000.0 - v0) / (v1 - v0), 1 / 3, places=6)    # the anchor stays at the same screen fraction
        v0, v1 = scale.zoom_about(0.0, 90_000.0, 1_000.0, 0.0001, lo, hi)
        self.assertAlmostEqual(v1 - v0, scale.MIN_SPAN_MS)
        v0, v1 = scale.zoom_about(10_000.0, 20_000.0, 15_000.0, 100.0, lo, hi)
        self.assertEqual((v0, v1), (lo, hi))                                    # zooming out never leaves the recording
        self.assertEqual(scale.pan_view(10.0, 110.0, -50.0, 0.0, 1000.0), (0.0, 100.0))
        self.assertEqual(scale.pan_view(10.0, 110.0, 5000.0, 0.0, 1000.0), (900.0, 1000.0))

    def test_the_letterbox(self):
        x, y, w, h = scale.fit_rect(800, 400, 320, 240)
        self.assertAlmostEqual(h, 400.0)
        self.assertAlmostEqual(w, 533.3333, places=3)
        self.assertAlmostEqual(x, 133.3333, places=3)
        self.assertEqual(y, 0.0)
        self.assertEqual(scale.fit_rect(0, 400, 320, 240), (0.0, 0.0, 0.0, 0.0))

    def test_gaze_speed_is_pixels_per_second_and_skips_empty_samples(self):
        import types
        nan = math.nan
        gaze = types.SimpleNamespace(t_ms=self.arr([0, 5, 10, 15, 20]), x=self.arr([0, 3, nan, 9, 9]), y=self.arr([0, 4, nan, 12, 12]))
        td = scale.gaze_speed(gaze)
        self.assertEqual((td.id, td.unit, td.group), ("derived_gaze_speed", "px/s", "Derived"))
        self.assertEqual(list(td.t), [5.0, 20.0])                               # the steps from or to an empty sample have no speed
        self.assertAlmostEqual(td.v[0], 1000.0)                                 # 5 px in 5 ms
        self.assertAlmostEqual(td.v[1], 0.0)

    def test_minutes_of_200_hz_data_are_decimated_fast(self):
        import array
        n = 200 * 60 * 30                                                       # 30 minutes
        t = array.array("d", (i * 5.0 for i in range(n)))
        v = array.array("d", (math.sin(i / 380.0) for i in range(n)))
        start = time.perf_counter()
        cols = scale.column_minmax(t, v, 0.0, n * 5.0, 1200)
        took = time.perf_counter() - start
        self.assertEqual(len(cols), 1200)
        self.assertLess(took, 1.5, f"{took:.3f} s for 360000 samples")          # about 0.05 s here; the limit only catches a slow-down by orders of magnitude


# ------------------------------------------------------------------------------------------------------------------------------ PyAV and PySide6 needed: the window
class QtWindowTests:
    """The main window with a made-up recording: docks, views on one decoder, theme, keys, timeline. A mixin: it runs once for each video player (the classes
    QtWindowPyAV and QtWindowQtMM below), so that the window is shown to work with either; what only one player has is tested only for it."""
    KIND = "pyav"                                                        # the player the window is made with (player_factory)
    EXPORT = "video"                                                     # which made-up export of STATE it opens

    @classmethod
    def setUpClass(cls):
        from gazewake_qt import appearance
        from gazewake_qt.window import MainWindow
        cls.app = qt_app()
        cls.tm = appearance.ThemeManager(cls.app, "light")
        cls.rec = data.load(STATE[cls.EXPORT]["path"])
        cls.settings = Path(STATE["tmp"].name) / f"window-settings-{cls.KIND}.ini"
        cls.win = MainWindow(cls.rec, cls.tm, settings_path=cls.settings, player_kind=cls.KIND)
        assert cls.win.ctl.player.kind == cls.KIND
        cls.win.setAnimated(False)
        cls.win.show()
        cls.pump(lambda: cls.win.ctl.current is not None)
        cls.pump(None, 0.2)

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.pump(None, 0.1)
        cls.app.setStyleSheet("")                                               # the style sheet is application wide: do not leak it into other tests
        theme.set_current(theme.LIGHT)

    @classmethod
    def pump(cls, condition=None, timeout=5.0):
        return selftest.pump(cls.app, condition, timeout)

    def setUp(self):
        from PySide6.QtWidgets import QApplication
        self.tm.set_choice("light")
        self.win.reset_layout()
        self.pump(None)                                                          # the layout and the sizes of the panels are settled before a test looks at them
        self.win.docks["video2"].hide()
        for w in list(self.win.extra_windows):
            w.close()
        self.win.activateWindow()
        self.pump(lambda: QApplication.activeWindow() is self.win, 1.0)
        self.ctl = self.win.ctl
        self.ctl.pause()
        self.ctl.seek_frame(5)
        self.pump(lambda: self.ctl.frame_index == 5)
        self.win.timeline.reset_view()

    def at(self, frac):
        rec = self.rec
        k = max(1, min(rec.n_frames - 2, int(frac * rec.n_frames)))
        return float(rec.frame_ms[k]) + 0.4 * float(rec.frame_ms[k + 1] - rec.frame_ms[k])

    def fence(self):
        """Wait until everything the player had on its way has arrived: it answers its commands in order, so a picture asked for now comes after all earlier ones
        (for a player that says `settled`, until it is idle)."""
        player = self.ctl.player
        if hasattr(player, "isSettled"):
            self.assertTrue(self.pump(lambda: player.isSettled))
            return
        seen = []
        player.frameReady.connect(lambda i, img, t: seen.append(i))
        player.refresh()
        self.assertTrue(self.pump(lambda: bool(seen)))

    def test_the_panels_exist_from_the_start_and_the_default_arrangement(self):
        D = self.win.docks
        self.assertEqual(sorted(D), ["map", "marks", "playback", "signals", "timeline", "video", "video2"])
        for key in ("video", "timeline", "signals", "map", "playback"):
            self.assertTrue(D[key].isVisible() and not D[key].isFloating(), key)
        self.assertFalse(D["video2"].isVisible())
        for key, d in D.items():
            self.assertEqual(d.objectName(), f"dock_{key}")                    # names are what saveState keys on
            self.assertIsNotNone(d.titleBarWidget(), key)
        self.assertGreater(D["video"].width(), D["signals"].width())
        self.assertGreater(D["timeline"].width(), self.win.width() - 40)         # the timeline spans the window; the central widget takes no room
        self.assertLess(D["playback"].height(), 140)

    def test_the_displayed_frame_is_the_frame_of_the_table_for_the_playhead_time(self):
        for frac in (0.05, 0.4, 0.75, 0.99):
            t = self.at(frac)
            want = self.rec.frame_index_at(t)
            self.ctl.seek_time(t)
            self.assertTrue(self.pump(lambda: self.win.video_view.frame_index == want), f"t={t}")
            self.assertAlmostEqual(self.win.video_view.time_ms, float(self.rec.frame_ms[want]), places=6)
            self.assertEqual(self.ctl.playhead_ms, t)
            self.assertTrue(self.win.playback.frame_label.text().startswith(f"frame {want:,}"))
            self.assertEqual(self.win.playback.slider.value(), want)

    def test_every_view_shows_the_same_frame_from_one_decoder(self):
        import threading
        d2 = self.win.show_second_video_dock()
        w2 = self.win.new_video_window()
        self.pump(None, 0.2)
        views = self.win.video_views()
        self.assertEqual(len(views), 3)
        self.fence()                                                             # nothing from the setUp is still on its way: the counts below are this seek's
        before, emitted = self.ctl.player.core.stats.converted, self.ctl.player.emitted
        t = self.at(0.6)
        want = self.rec.frame_index_at(t)
        self.ctl.seek_time(t)
        self.assertTrue(self.pump(lambda: all(v.frame_index == want for v in views)))
        self.assertEqual(self.ctl.player.emitted - emitted, 1, "one picture is handed out, however many views")
        if self.KIND == "pyav":
            self.assertEqual(self.ctl.player.core.stats.converted - before, 1, "one conversion, however many views")
        self.assertEqual(len({v.image.cacheKey() for v in views}), 1, "the same picture object")
        self.assertEqual(len(selftest.player_threads(self.ctl.player)), 1, "one decoder thread (a Python thread for PyAV, the converter QThread for Qt Multimedia)")
        self.assertTrue(w2.isWindow() and w2.parent() is None and d2.isFloating() and d2.isWindow())
        late = self.win.new_video_window()                                       # a view that joins late shows the picture on screen at once
        self.assertEqual(late.view.frame_index, want)
        w2.close()
        late.close()
        self.pump(lambda: not self.win.extra_windows)
        self.assertEqual(len(self.win.video_views()), 2)

    def test_floating_a_panel_makes_it_a_separate_top_level_window_and_dragging_the_title_does_it_too(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        vd = self.win.docks["video"]
        self.assertFalse(vd.isWindow())
        vd.setFloating(True)
        self.pump(lambda: vd.isFloating())
        self.assertTrue(vd.isWindow() and vd.isVisible())
        vd.titleBarWidget().float_btn.click()
        self.pump(lambda: not vd.isFloating())
        self.assertFalse(vd.isWindow())
        self.assertIs(vd.parent(), self.win)
        mp = self.win.docks["map"]
        bar = mp.titleBarWidget()
        start = QPoint(40, 12)
        QTest.mousePress(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        for i in range(1, 12):
            QTest.mouseMove(bar, start + QPoint(i * 12, i * 12))
            self.app.processEvents()
        QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start + QPoint(140, 140))
        self.assertTrue(self.pump(lambda: mp.isFloating(), 2.0))
        self.assertTrue(mp.isWindow())

    def test_closed_panels_come_back_from_the_view_menu(self):
        sg = self.win.docks["signals"]
        sg.close()
        self.pump(None, 0.1)
        self.assertFalse(sg.isVisible())
        action = sg.toggleViewAction()
        self.assertIn(action, self.win.menu_view.actions())
        action.trigger()
        self.assertTrue(self.pump(lambda: sg.isVisible()))

    def test_tabbing_two_panels(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QTabBar
        self.win.tabifyDockWidget(self.win.docks["signals"], self.win.docks["map"])
        self.pump(None, 0.2)
        self.assertEqual(sorted(d.objectName() for d in self.win.tabifiedDockWidgets(self.win.docks["signals"])), ["dock_map", "dock_marks"])       # (the Marks panel is a tab beside the signals list from the start)
        bars = self.win.findChildren(QTabBar)
        self.assertTrue(bars and all(b.elideMode() == Qt.TextElideMode.ElideNone for b in bars), "tab names are not cut short")

    def test_save_restore_and_reset_layout(self):
        win = self.win
        win.tabifyDockWidget(win.docks["signals"], win.docks["map"])
        win.docks["timeline"].setFloating(True)
        win.docks["timeline"].resize(700, 300)
        win.docks["timeline"].move(40, 360)
        self.pump(None, 0.3)
        snap = win.layout_snapshot()
        state = bytes(win.save_layout())
        win.reset_layout()
        self.pump(None, 0.3)
        default = win.layout_snapshot()
        self.assertNotEqual(snap, default)
        self.assertTrue(win.restore_layout())
        self.pump(None, 0.3)
        self.assertEqual(win.layout_snapshot(), snap)
        self.assertTrue(win.docks["timeline"].isFloating())
        self.assertEqual(bytes(win.saveState(1)), state)
        from gazewake_qt.window import LayoutSettings
        loaded = LayoutSettings(self.settings).load_layout()                   # the settings file holds it
        self.assertEqual(bytes(loaded[0]), state)
        win.reset_layout()
        self.pump(None, 0.3)
        self.assertEqual(win.layout_snapshot(), default)

    def test_a_missing_saved_layout_is_not_an_error_and_the_theme_choice_is_remembered(self):
        from gazewake_qt.window import LayoutSettings
        empty = Path(STATE["tmp"].name) / "no-layout.ini"
        s = LayoutSettings(empty)
        self.assertIsNone(s.load_layout())
        self.assertEqual(s.theme_choice("system"), "system")
        s.set_theme_choice("dark")
        self.assertEqual(LayoutSettings(empty).theme_choice("system"), "dark")
        s.set_theme_choice("sepia")                                              # a stored value that is not a choice falls back
        self.assertEqual(LayoutSettings(empty).theme_choice("light"), "light")

    def test_switching_the_theme_changes_the_style_sheet_the_palette_and_the_pixels(self):
        win, tm = self.win, self.tm
        seen = {}
        for choice in ("light", "dark"):
            tm.set_choice(choice)
            self.pump(None, 0.1)
            seen[choice] = (tm.stylesheet, self.app.styleSheet(), self.app.palette().window().color().name(), win.timeline.grab().toImage().pixelColor(300, 20).name(),
                            theme.current().name)
        self.assertNotEqual(seen["light"][0], seen["dark"][0])
        self.assertEqual(seen["dark"][0], seen["dark"][1])                       # what the manager built is what the program uses
        self.assertNotEqual(seen["light"][2], seen["dark"][2])
        self.assertNotEqual(seen["light"][3], seen["dark"][3])
        self.assertEqual((seen["light"][4], seen["dark"][4]), ("light", "dark"))
        tm.set_choice("system")                                                   # the headless platform cannot tell: light
        self.assertEqual((tm.choice, tm.name), ("system", "light"))
        with self.assertRaises(ValueError):
            tm.set_choice("sepia")

    def test_the_theme_menu_switches_at_run_time_and_remembers_the_choice(self):
        from gazewake_qt.window import LayoutSettings
        self.win.theme_actions["dark"].trigger()
        self.assertEqual((self.tm.choice, self.tm.name), ("dark", "dark"))
        self.assertTrue(self.win.theme_actions["dark"].isChecked())
        self.assertEqual(LayoutSettings(self.settings).theme_choice(), "dark")

    def test_keys_play_pause_and_step_in_every_window(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        win, ctl = self.win, self.ctl
        ctl.seek_frame(40)
        self.pump(lambda: ctl.frame_index == 40)
        QTest.keyClick(win, Qt.Key.Key_Right)
        self.assertTrue(self.pump(lambda: ctl.frame_index == 41))
        QTest.keyClick(win, Qt.Key.Key_Left)
        QTest.keyClick(win, Qt.Key.Key_Left)
        self.assertTrue(self.pump(lambda: ctl.frame_index == 39))
        ms = ctl.playhead_ms
        QTest.keyClick(win, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        want = self.rec.frame_index_at(ms + 1000.0)
        self.assertTrue(self.pump(lambda: ctl.frame_index == want))
        QTest.keyClick(win, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        self.assertTrue(self.pump(lambda: ctl.frame_index == self.rec.frame_index_at(ms)))
        QTest.keyClick(win, Qt.Key.Key_Space)
        self.assertTrue(self.pump(lambda: ctl.playing))
        QTest.keyClick(win, Qt.Key.Key_Space)
        self.assertTrue(self.pump(lambda: not ctl.playing))
        self.fence()
        at = ctl.frame_index
        self.fence()
        self.assertEqual(ctl.frame_index, at, "nothing arrives after the pause")
        w2 = win.new_video_window()
        self.pump(None, 0.2)
        before = ctl.frame_index
        QTest.keyClick(w2, Qt.Key.Key_Right)
        self.assertTrue(self.pump(lambda: ctl.frame_index == before + 1))
        w2.close()

    def test_stepping_before_the_start_and_after_the_end_stays_in_the_video(self):
        ctl = self.ctl
        ctl.seek_frame(0)
        ctl.step(-1)
        self.assertEqual(ctl.target_index, 0)
        ctl.seek_frame(self.rec.n_frames - 1)
        ctl.step(1)
        ctl.step(1)
        self.assertEqual(ctl.target_index, self.rec.n_frames - 1)
        self.assertTrue(self.pump(lambda: ctl.frame_index == self.rec.n_frames - 1))

    def test_timeline_click_drag_zoom_pan_and_reset(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        tl, ctl = self.win.timeline, self.ctl
        y = 120
        x = int(tl.x_at(ctl.duration_ms * 0.5))
        QTest.mouseClick(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, y))
        want = tl.time_at(x)
        self.assertTrue(self.pump(lambda: ctl.frame_index == self.rec.frame_index_at(want)))
        self.assertAlmostEqual(ctl.playhead_ms, want, delta=0.01)
        QTest.mousePress(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, y))
        for dx in range(0, 120, 20):
            QTest.mouseMove(tl, QPoint(x + dx, y))
        QTest.mouseRelease(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x + 100, y))
        self.assertTrue(self.pump(lambda: ctl.frame_index == self.rec.frame_index_at(tl.time_at(x + 100))))
        anchor = tl.time_at(x + 100)
        span = tl.v1 - tl.v0
        ev = QWheelEvent(QPointF(x + 100, y), QPointF(tl.mapToGlobal(QPoint(x + 100, y))), QPoint(0, 0), QPoint(0, 240), Qt.MouseButton.NoButton,
                         Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(tl, ev)
        self.assertLess(tl.v1 - tl.v0, span * 0.7)
        self.assertAlmostEqual(tl.time_at(x + 100), anchor, delta=(tl.v1 - tl.v0) / tl.plot_w() * 1.5)
        a0, narrow = tl.v0, tl.v1 - tl.v0
        QTest.mousePress(tl, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, QPoint(400, y))
        QTest.mouseMove(tl, QPoint(460, y))
        QTest.mouseRelease(tl, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, QPoint(460, y))
        self.assertLess(tl.v0, a0)
        self.assertAlmostEqual(tl.v1 - tl.v0, narrow)
        QTest.mouseDClick(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(x, y))
        self.assertEqual((tl.v0, tl.v1), (0.0, ctl.duration_ms))

    def test_the_view_follows_the_playhead_when_it_leaves_the_zoomed_window(self):
        tl, ctl = self.win.timeline, self.ctl
        tl.set_view(0.0, ctl.duration_ms * 0.2)
        ctl.seek_time(ctl.duration_ms * 0.6)
        self.pump(None, 0.1)
        self.assertTrue(tl.v0 <= ctl.playhead_ms <= tl.v1)

    def test_the_signals_list_shows_and_hides_tracks_and_lanes(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        tl, ctl, panel = self.win.timeline, self.ctl, self.win.signals_panel
        ids = [t.id for t in ctl.tracks]
        self.assertIn("derived_gaze_speed", ids)
        self.assertEqual(set(panel.rows), set(ids) | {"fixations", "saccades", "blinks"})
        shown = {i for i in ids if ctl.is_visible(i)}
        self.assertEqual(len(shown), 3)
        for key, row in panel.rows.items():
            self.assertEqual(row.isChecked(), ctl.is_visible(key), key)
        rows0, built0 = len(tl.rows()), tl.layers_built
        victim = next(i for i in ids if i not in shown)
        QTest.mouseClick(panel.rows[victim], Qt.MouseButton.LeftButton)
        tl.grab()
        self.assertTrue(ctl.is_visible(victim))
        self.assertEqual(len(tl.rows()), rows0 + 1)
        self.assertGreater(tl.layers_built, built0)
        ctl.set_visible("blinks", False)
        QTest.mouseClick(panel.rows["fixations"], Qt.MouseButton.LeftButton)
        self.assertFalse(ctl.is_visible("fixations"))
        self.assertEqual([k for k in (r[1] for r in tl.rows()) if k in ("fixations", "saccades", "blinks")], ["saccades"])
        self.assertFalse(panel.rows["blinks"].isChecked(), "the list follows a change made elsewhere")
        for key in ("fixations", "blinks"):
            ctl.set_visible(key, True)
        ctl.set_visible(victim, False)

    def test_a_focused_check_row_keeps_space_and_the_transport_controls_do_not_take_focus(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        rows = self.win.signals_panel.rows
        row = rows["sig_imu_roll"] if "sig_imu_roll" in rows else next(iter(rows.values()))
        was = row.isChecked()
        row.setFocus()
        self.pump(None, 0.05)
        QTest.keyClick(row, Qt.Key.Key_Space)
        self.assertNotEqual(row.isChecked(), was, "Space toggles the focused row")
        self.assertFalse(self.ctl.playing, "and does not start the video")
        self.ctl.set_visible(row.key, was)
        for b in (self.win.playback.play_btn, self.win.playback.back_btn, self.win.playback.fwd_btn, self.win.playback.slider):
            self.assertEqual(b.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_the_playback_bar_buttons_speed_and_slider(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        bar, ctl = self.win.playback, self.ctl
        ctl.seek_frame(30)
        self.pump(lambda: ctl.frame_index == 30)
        bar.fwd_btn.click()
        self.assertTrue(self.pump(lambda: ctl.frame_index == 31))
        bar.back_btn.click()
        self.assertTrue(self.pump(lambda: ctl.frame_index == 30))
        bar.speed_buttons[2.0].click()
        self.assertEqual(ctl.speed, 2.0)
        self.assertTrue(self.pump(lambda: ctl.player.core.speed == 2.0), "the speed reaches the decoder thread's clock")
        self.assertTrue(bar.speed_buttons[2.0].isChecked() and not bar.speed_buttons[1.0].isChecked())
        bar.speed_buttons[1.0].click()
        self.assertTrue(self.pump(lambda: ctl.player.core.speed == 1.0))
        QTest.mouseClick(bar.slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, bar.slider.rect().center())
        self.assertTrue(self.pump(lambda: abs(ctl.frame_index - self.rec.n_frames // 2) <= 3), "a click on the slider jumps there")

    def test_play_pause_button_follows_the_player(self):
        bar, ctl = self.win.playback, self.ctl
        ctl.play()
        self.assertTrue(self.pump(lambda: ctl.playing))
        self.assertEqual(bar.play_btn.toolTip(), "Pause (Space)")
        ctl.pause()
        self.assertTrue(self.pump(lambda: not ctl.playing))
        self.assertEqual(bar.play_btn.toolTip(), "Play (Space)")

    def test_the_video_view_letterboxes_and_maps_the_gaze_into_the_picture(self):
        view, rec = self.win.video_view, self.rec
        self.ctl.seek_frame(20)
        self.pump(lambda: view.frame_index == 20)
        r = view.picture_rect()
        self.assertAlmostEqual(r.width() / r.height(), view.image.width() / view.image.height(), places=3)
        self.assertTrue(abs(r.center().x() - view.width() / 2) < 1 and abs(r.center().y() - view.height() / 2) < 1, "centred")
        self.assertLessEqual(r.width(), view.width() + 1e-6)
        self.assertLessEqual(r.height(), view.height() + 1e-6)
        tl, br = view.map_gaze(0, 0), view.map_gaze(rec.width, rec.height)
        self.assertEqual((tl.x(), tl.y()), (r.x(), r.y()))
        self.assertAlmostEqual(br.x(), r.right())
        self.assertAlmostEqual(br.y(), r.bottom())
        found = None
        for i in range(0, rec.n_frames, 3):
            self.ctl.seek_frame(i)
            self.pump(lambda: view.frame_index == i)
            gp = view.gaze_point()
            if gp is not None:
                found = (i, gp)
                break
        self.assertIsNotNone(found, "some frame has a gaze point")
        g = rec.gaze_at(self.ctl.frame_time(found[0]))
        self.assertEqual(found[1][0], view.map_gaze(g[0], g[1]))

    def test_the_gaze_ring_can_be_switched_off_and_the_picture_changes(self):
        view = self.win.video_view
        self.addCleanup(setattr, self.rec, "width", self.rec.width)
        self.addCleanup(setattr, self.rec, "height", self.rec.height)
        self.rec.width, self.rec.height = 1600, 1200               # the generator's gaze table lies in a 1600 x 1200 frame although its video is small
        view.update()
        found = None
        for i in range(self.rec.n_frames):
            self.ctl.seek_frame(i)
            self.pump(lambda: view.frame_index == i)
            gp = view.gaze_point()
            if gp is not None and not gp[1] and view.picture_rect().contains(gp[0]):
                found = i
                break
        self.assertIsNotNone(found, f"a frame whose gaze point lies inside the picture (gaze x {min(self.rec.gaze.x):.0f}..{max(self.rec.gaze.x):.0f}, size {self.rec.width}x{self.rec.height})")
        self.ctl.set_overlay(gaze=True, trail=False)
        with_ring = view.grab().toImage()
        self.ctl.set_overlay(gaze=False, trail=False)
        without = view.grab().toImage()
        self.ctl.set_overlay(gaze=True, trail=True)
        self.assertNotEqual(with_ring, without)
        self.assertTrue(self.win.act_gaze.isChecked())

    def test_icons_draw_in_the_theme_colour_at_any_size(self):
        from PySide6.QtGui import QIcon
        from gazewake_qt import icons
        self.assertEqual(sorted(icons.PATHS), ["close", "layout", "map", "pause", "play", "signals", "step_back", "step_forward", "theme", "undock"])
        colours = {}
        for choice in ("light", "dark"):
            self.tm.set_choice(choice)
            for name in icons.PATHS:
                for size in (16, 24, 48):
                    img = icons.icon(name).pixmap(size, size).toImage()
                    self.assertEqual((img.width(), img.height()), (size, size))
                    opaque = sum(1 for y in range(size) for x in range(size) if img.pixelColor(x, y).alpha() > 128)
                    self.assertGreater(opaque, size // 2, f"{name} {size}")
                    self.assertLess(opaque, size * size * 0.9, f"{name} {size} is not a solid square")
            colours[choice] = icons.icon("play").pixmap(48, 48).toImage().pixelColor(20, 24).name()
            self.assertEqual(colours[choice], theme.current().text_dim)
            hot = icons.icon("play").pixmap(48, 48, QIcon.Mode.Active).toImage().pixelColor(20, 24).name()
            self.assertEqual(hot, theme.current().text)
        self.assertNotEqual(colours["light"], colours["dark"])
        self.assertEqual(icons.icon("play", "on_accent").pixmap(48, 48).toImage().pixelColor(20, 24).name(), theme.current().on_accent)
        with self.assertRaises(KeyError):
            icons.icon("nope")

    def test_the_timeline_repaints_from_a_cached_picture(self):
        tl = self.win.timeline
        tl.grab()
        built = tl.layers_built
        for i in range(20):
            self.ctl.seek_frame(10 + i)
            tl.repaint()
        self.assertEqual(tl.layers_built, built, "the playhead moves without drawing the tracks again")
        self.assertLess(tl.last_paint_ms, 50.0)
        tl.zoom(0.5)
        tl.grab()
        self.assertGreater(tl.layers_built, built, "zooming does draw them again")

    def test_a_30_minute_track_draws_in_well_under_a_second(self):
        import array
        from PySide6.QtGui import QColor, QPainter, QPixmap
        from gazewake_qt.timeline import draw_track
        n = 200 * 60 * 30
        syn = scale.TrackData("syn", "Synthetic", "u", "Test", array.array("d", (i * 5.0 for i in range(n))), array.array("d", (math.sin(i / 380.0) for i in range(n))))
        pm = QPixmap(1200, 140)
        pm.fill(QColor("#101820"))
        p = QPainter(pm)
        took = {}
        for label, (v0, v1) in (("full", (0.0, n * 5.0)), ("minute", (600_000.0, 660_000.0)), ("two seconds", (600_000.0, 602_000.0))):
            start = time.perf_counter()
            mode, points = draw_track(p, syn, 0.0, 0.0, 1200.0, 140.0, v0, v1, QColor("#3ccad6"))
            took[label] = (time.perf_counter() - start, mode, points)
        p.end()
        self.assertEqual(took["full"][1], "envelope")
        self.assertEqual(took["two seconds"][1], "line")
        for label, (secs, _mode, _points) in took.items():
            self.assertLess(secs, 1.0, f"{label}: {secs:.3f} s")

    def test_a_step_while_playing_pauses_and_a_late_picture_does_not_pull_the_playhead_back(self):
        ctl = self.ctl
        ctl.seek_frame(50)
        self.pump(lambda: ctl.frame_index == 50)
        ctl.play()
        self.assertTrue(self.pump(lambda: ctl.playing and ctl.frame_index > 52, 4.0))
        ctl.step(-1)
        target = ctl.target_index
        self.assertTrue(self.pump(lambda: not ctl.playing))
        self.assertTrue(self.pump(lambda: ctl.frame_index == target, 3.0))
        self.assertAlmostEqual(ctl.playhead_ms, float(self.rec.frame_ms[target]), places=6)


@unittest.skipUnless(HAVE_AV and HAVE_QT, "PyAV (av) and PySide6 are needed")
class QtWindowPyAV(QtWindowTests, unittest.TestCase):
    """The window on the PyAV player, with the made-up clip that is hard on a decoder (B-frames, a varying frame rate)."""
    KIND, EXPORT = "pyav", "video"


def _qtmm_missing():
    if not (HAVE_AV and HAVE_QT):
        return "PyAV (the clip maker) and PySide6 are needed"
    from gazewake_qt import player_factory
    return player_factory.available_kinds()["qtmm"] or ""


@unittest.skipIf(_qtmm_missing(), _qtmm_missing() or "the Qt Multimedia player can be made")
class QtWindowQtMM(QtWindowTests, unittest.TestCase):
    """The window on the Qt Multimedia player, with a clip like the public Neon samples (no B-frames, a closed GOP, 30 fps with 1 ms jitter): the typical case. The known
    failures of that player (gazewake_qt/README.txt) concern hard clips and large pictures, which a window test does not use."""
    KIND, EXPORT = "qtmm", "neon_like"


# ------------------------------------------------------------------------------------------------------------------------------ the small defects (track B3)
@unittest.skipUnless(HAVE_QT, "PySide6 is needed")
class SmallDefects(unittest.TestCase):
    """Each defect was written down as a failing test first (see the commit message): a second video dock that is not saved, a window that comes back at another
    place and size, a late picture that pulls the playhead back, overlay colours that are not the theme's, 'follow the system' that stays dark, tests that sleep.
    They use a scripted player double (tests/qt_long_helpers.py), so they need no video and no PyAV."""

    @classmethod
    def setUpClass(cls):
        from gazewake_qt import appearance
        cls.app = qt_app()
        cls.tm = appearance.ThemeManager(cls.app, "light")
        cls.rec = data.load(STATE["plain"]["path"])
        cls.windows = []

    @classmethod
    def tearDownClass(cls):
        for w in cls.windows:
            w.close()
        cls.app.setStyleSheet("")
        theme.set_current(theme.LIGHT)

    def drain(self):
        from qt_long_helpers import drain
        drain(self.app)

    def controller(self, auto=False):
        from qt_long_helpers import FakePlayer
        from gazewake_qt.controller import Controller
        return Controller(self.rec, player=FakePlayer(self.rec.frame_ms, auto=auto))

    def window(self, ini, tm=None):
        from gazewake_qt.window import MainWindow
        win = MainWindow(self.rec, tm or self.tm, settings_path=Path(STATE["tmp"].name) / ini, controller=self.controller(auto=True))
        win.setAnimated(False)
        self.windows.append(win)
        return win

    # ---- (1) the second video dock
    def test_the_second_video_dock_is_saved_and_comes_back_where_it_was(self):
        win = self.window("second-dock.ini")
        win.show()
        self.drain()
        d2 = win.show_second_video_dock()
        d2.resize(500, 380)
        d2.move(120, 140)
        self.drain()
        want = d2.geometry()
        self.assertTrue(d2.isFloating() and d2.isVisible())
        win.save_layout()
        win.close()
        again = self.window("second-dock.ini")                       # a new window and a new settings object: nothing is shared with the first
        again.show()
        self.drain()
        self.assertFalse(again.docks["video2"].isVisible(), "a fresh window starts without it")
        self.assertTrue(again.restore_layout())
        self.drain()
        d = again.docks["video2"]
        self.assertTrue(d.isFloating() and d.isVisible(), "the second video dock is floating and shown again")
        self.assertEqual((d.width(), d.height()), (want.width(), want.height()))
        self.assertEqual((d.x(), d.y()), (want.x(), want.y()))
        self.assertIn(d.toggleViewAction(), again.menu_view.actions(), "the View menu can show and hide it like the other panels")

    def test_a_hidden_second_video_dock_stays_hidden_after_a_restore(self):
        win = self.window("second-hidden.ini")
        win.show()
        self.drain()
        win.save_layout()
        again = self.window("second-hidden.ini")
        again.show()
        self.assertTrue(again.restore_layout())
        self.drain()
        self.assertFalse(again.docks["video2"].isVisible())
        self.assertEqual(again.layout_snapshot()["video2"]["floating"], False)

    # ---- (2) the window's own place and size
    def test_the_window_comes_back_at_its_place_and_size_also_when_the_first_show_is_still_ahead(self):
        win = self.window("geometry.ini")
        win.resize(701, 477)                                            # inside the 800 x 600 screen of the headless platform: a restore keeps a window on the screen
        win.move(41, 57)
        win.show()
        self.drain()
        saved = (win.x(), win.y(), win.width(), win.height())
        side = win.docks["signals"].width()
        win.save_layout()
        win.close()
        again = self.window("geometry.ini")
        again.show()
        self.assertTrue(again.restore_layout())                         # right after show(): the default sizes that show() schedules must not undo it
        self.drain()
        self.assertEqual((again.x(), again.y(), again.width(), again.height()), saved)
        self.assertAlmostEqual(again.docks["signals"].width(), side, delta=2, msg="the panels keep the sizes of the saved layout")

    def test_the_window_geometry_is_saved_when_the_window_closes(self):
        win = self.window("geometry-close.ini")
        win.resize(601, 403)
        win.move(33, 44)
        win.show()
        self.drain()
        saved = (win.x(), win.y(), win.width(), win.height())
        win.close()                                                    # no "Save layout": the place of the window is remembered by itself
        again = self.window("geometry-close.ini")
        self.assertTrue(again.restore_window())
        again.show()
        self.drain()
        self.assertEqual((again.x(), again.y(), again.width(), again.height()), saved)
        none = self.window("geometry-none.ini")
        self.assertFalse(none.restore_window(), "nothing saved: nothing restored, and no error")

    def test_the_default_size_is_cut_to_the_usable_area_of_a_small_screen(self):
        win = self.window("small-screen.ini")
        from gazewake_qt.window import real_screen_infos
        win.screens_provider = real_screen_infos                           # the platform's own (800 x 800) screen, not the virtual big one that headless runs use
        area = win.screen().availableGeometry()
        win.resize(area.width() + 600, area.height() + 400)                # bigger than the screen, like the default 1480 x 940 on a laptop at 150 % scaling
        self.assertTrue(win.fit_to_screen())
        self.assertLessEqual(win.width(), area.width())
        self.assertLessEqual(win.height(), area.height())
        self.assertGreater(win.width(), area.width() // 2)
        self.assertFalse(win.fit_to_screen(), "a window that fits is left alone")

    def test_a_maximised_window_comes_back_maximised(self):
        from PySide6.QtCore import Qt
        win = self.window("maximised.ini")
        win.showMaximized()
        self.drain()
        if not win.isMaximized():
            self.skipTest("this platform does not maximise a window (the real desktop is checked by hand)")
        win.close()
        again = self.window("maximised.ini")
        self.assertTrue(again.restore_window())
        again.show()
        self.drain()
        self.assertTrue(bool(again.windowState() & Qt.WindowState.WindowMaximized))

    # ---- (3) a picture that was asked for before a seek
    def test_a_late_picture_never_pulls_the_playhead_back_after_a_seek_during_play(self):
        for target in (10, 200):                                       # a seek back and a seek forward
            ctl = self.controller()
            fake = ctl.player
            shown, positions = [], []
            ctl.frameShown.connect(lambda i, img, ms: shown.append(i))
            ctl.positionChanged.connect(lambda ms, i: positions.append(i))
            ctl.seek_frame(50)
            fake.deliver(50)
            ctl.play()
            fake.deliver(51)
            fake.deliver(52)
            self.assertEqual(ctl.target_index, 52)
            del shown[:], positions[:]
            ctl.seek_frame(target)                                     # pictures 53 and 54 were asked for before the seek and are still on their way
            fake.deliver(53)
            fake.deliver(54)
            self.assertEqual(ctl.target_index, target, f"seek to {target}: the playhead stays where the person put it")
            self.assertEqual(ctl.playhead_ms, ctl.frame_time(target))
            self.assertEqual(positions, [target], "no position other than the seek's was announced")
            self.assertNotIn(53, shown, "a picture from before the seek is not shown after it")
            fake.deliver(target)
            fake.deliver(target + 1)
            self.assertEqual(shown, [target, target + 1])
            self.assertEqual(ctl.target_index, target + 1, "after the answer to the seek the playhead follows the pictures again")
            ctl.close()

    def test_two_seeks_during_play_answer_in_order_and_the_playhead_stays_on_the_last(self):
        ctl = self.controller()
        fake = ctl.player
        shown = []
        ctl.frameShown.connect(lambda i, img, ms: shown.append(i))
        ctl.seek_frame(20)
        fake.deliver(20)
        ctl.play()
        fake.deliver(21)
        ctl.seek_frame(100)
        ctl.seek_frame(150)
        fake.deliver(22)                                               # stale
        fake.deliver(100)                                              # the answer to the first seek: shown (live scrubbing), the playhead is already on 150
        self.assertEqual(ctl.target_index, 150)
        fake.deliver(150)
        fake.deliver(151)
        self.assertEqual(shown, [20, 21, 100, 150, 151])
        self.assertEqual(ctl.target_index, 151)
        ctl.close()

    def test_an_error_gives_the_pictures_back_their_say(self):
        ctl = self.controller()
        fake = ctl.player
        ctl.seek_frame(20)
        fake.deliver(20)
        ctl.play()
        ctl.seek_frame(90)
        fake.errorOccurred.emit("Picture 90 could not be found.")      # the answer will never come
        fake.deliver(21)
        self.assertEqual(ctl.target_index, 21, "pictures count again after an error")
        ctl.close()

    def test_a_paused_player_shows_every_picture_it_delivers(self):
        ctl = self.controller()
        fake = ctl.player
        shown = []
        ctl.frameShown.connect(lambda i, img, ms: shown.append(i))
        ctl.seek_frame(30)
        ctl.seek_frame(60)
        fake.deliver(30)
        fake.deliver(60)
        self.assertEqual(shown, [30, 60])
        ctl.close()

    def test_a_player_that_warns_or_cannot_show_a_picture_is_heard_by_the_window(self):
        """The Qt Multimedia player has a `warning` signal and an `unavailable` signal (index) that the PyAV player does not have: the window listens when they are there."""
        from PySide6.QtCore import Signal
        from qt_long_helpers import FakePlayer
        from gazewake_qt.controller import Controller
        from gazewake_qt.window import MainWindow

        class Voice(FakePlayer):
            warning = Signal(str)
            unavailable = Signal(int)

            @property
            def warnings(self):
                return ["This video has B-frames."]
        ctl = Controller(self.rec, player=Voice(self.rec.frame_ms, auto=True))
        win = MainWindow(self.rec, self.tm, controller=ctl)
        self.windows.append(win)
        win.show()
        self.drain()
        self.assertEqual(ctl.warnings, ["This video has B-frames."], "what the player already knew when the controller was made")
        self.assertIn("B-frames", win.statusBar().currentMessage())
        ctl.player.warning.emit("The colours of this video may be off.")
        ctl.player.warning.emit("The colours of this video may be off.")
        self.assertEqual(ctl.warnings, ["This video has B-frames.", "The colours of this video may be off."], "each sentence once")
        self.assertIn("colours", win.statusBar().currentMessage())
        ctl.seek_frame(12)
        before = win.video_view.grab().toImage()
        ctl.player.unavailable.emit(40)
        self.drain()
        self.assertEqual(win.video_view.unavailable[0], 40)
        self.assertIn("40", win.statusBar().currentMessage())
        self.assertNotEqual(win.video_view.grab().toImage(), before, "the view says that the picture cannot be shown")
        ctl.seek_frame(13)
        self.assertIsNone(win.video_view.unavailable, "the next picture takes the message away")

    # ---- (4) the overlay colours
    def test_the_video_overlay_colours_are_theme_tokens_and_readable_in_both_themes(self):
        ratio = theme.contrast_ratio
        for t in (theme.LIGHT, theme.DARK):
            for name in ("video_ring", "video_ring_core", "video_trail", "video_text", "video_text_bg", "video_halo"):
                self.assertRegex(getattr(t, name), r"^#[0-9a-f]{6}$", f"{t.name}.{name}")
            for under in ("#000000", "#ffffff", t.video_bg):            # the picture may be black, white or empty
                box = theme.mix(under, t.video_text_bg, theme.VIDEO_TEXT_BG_ALPHA)
                self.assertGreaterEqual(ratio(t.video_text, box), 4.5, f"{t.name}: readout text on its box over {under}")
                halo = theme.mix(under, t.video_halo, theme.VIDEO_HALO_ALPHA)
                self.assertGreaterEqual(ratio(t.video_ring, halo), 3.0, f"{t.name}: gaze ring on its halo over {under}")
                self.assertGreaterEqual(ratio(t.video_ring_core, halo), 3.0, f"{t.name}: gaze centre on its halo over {under}")
            self.assertGreaterEqual(ratio(t.video_trail, t.video_bg), 4.5, f"{t.name}: trail on the empty video well")
            self.assertGreaterEqual(ratio(t.video_ring, t.video_bg), 3.0, t.name)

    def test_the_video_view_draws_no_colour_of_its_own(self):
        import re
        text = (ROOT / "gazewake_qt" / "video_view.py").read_text(encoding="utf-8")
        code = "\n".join(line.split("#", 1)[0] if "#" in line and not re.search(r"[\"']#", line) else line for line in text.splitlines())
        self.assertEqual(re.findall(r"[\"']#[0-9a-fA-F]{3,8}[\"']", code), [], "a hex colour in video_view.py")
        self.assertEqual(re.findall(r"QColor\(\s*\d", code), [], "a QColor made from numbers in video_view.py")

    def test_the_overlay_follows_the_theme_when_it_changes(self):
        from PySide6.QtGui import QColor
        from gazewake_qt.video_view import VideoView
        ctl = self.controller(auto=True)
        view = VideoView(ctl, self.tm, title="")
        ctl.seek_frame(5)
        self.assertEqual(view.overlay_colours()["text"], QColor(theme.current().video_text).name())
        self.tm.set_choice("dark")
        self.assertEqual(view.overlay_colours()["ring"], QColor(theme.DARK.video_ring).name())
        self.tm.set_choice("light")
        self.assertEqual(view.overlay_colours()["ring"], QColor(theme.LIGHT.video_ring).name())
        ctl.close()

    # ---- (5) "follow the system"
    def test_follow_the_system_leaves_a_fixed_theme_and_follows_the_system_again(self):
        """Qt reports an override that the program set itself (`setColorScheme`) back from `colorScheme()` as if the system had said it, as the Windows platform does:
        a double that has this rule shows the bug that 'Dark, then Follow the system' stayed dark."""
        from PySide6.QtCore import QObject, Qt, Signal
        from gazewake_qt import appearance

        class Hints(QObject):
            colorSchemeChanged = Signal(Qt.ColorScheme)

            def __init__(self):
                super().__init__()
                self.os, self.override = Qt.ColorScheme.Light, Qt.ColorScheme.Unknown

            def colorScheme(self):
                return self.override if self.override != Qt.ColorScheme.Unknown else self.os

            def setColorScheme(self, scheme):
                before = self.colorScheme()
                self.override = scheme
                if self.colorScheme() != before:
                    self.colorSchemeChanged.emit(self.colorScheme())

            def operating_system_says(self, scheme):                   # the person changes the setting of the operating system
                before = self.colorScheme()
                self.os = scheme
                if self.colorScheme() != before:
                    self.colorSchemeChanged.emit(self.colorScheme())

        hints = Hints()
        self.app.styleHints = lambda: hints                            # the program asks its application for the hints: this one answers
        self.addCleanup(lambda: self.app.__dict__.pop("styleHints", None))
        tm = appearance.ThemeManager(self.app, "system")
        self.assertEqual(tm.name, "light")
        tm.set_choice("dark")
        self.assertEqual(tm.name, "dark")
        tm.set_choice("system")
        self.assertEqual(tm.name, "light", "the system is light: 'Follow the system' must show light after 'Dark'")
        hints.operating_system_says(Qt.ColorScheme.Dark)                # the system turns dark while the program runs
        self.assertEqual(tm.name, "dark")
        hints.operating_system_says(Qt.ColorScheme.Light)
        self.assertEqual(tm.name, "light")
        tm.set_choice("light")
        hints.operating_system_says(Qt.ColorScheme.Dark)
        self.assertEqual(tm.name, "light", "a fixed choice is not moved by the system")
        tm.set_choice("system")
        self.assertEqual(tm.name, "dark", "and 'Follow the system' takes what the system says now")

    # ---- (6) no test sleeps
    def test_our_own_test_files_and_the_self_test_do_not_sleep(self):
        offenders = []
        for path in (ROOT / "tests" / "test_qt_spike.py", ROOT / "tests" / "test_qt_long.py", ROOT / "tests" / "qt_long_helpers.py", ROOT / "gazewake_qt" / "selftest.py"):
            if not path.exists():
                continue
            for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "sleep":
                    offenders.append(f"{path.name}:{node.lineno}")
        self.assertEqual(offenders, [])


@unittest.skipUnless(HAVE_AV and HAVE_QT, "PyAV (av) and PySide6 are needed")
class SelfTestRun(unittest.TestCase):
    """`python -m gazewake_qt --selftest` end to end (on the made-up clip of this test run)."""

    def run_selftest(self, kind, export):
        import json
        import threading
        app = qt_app()
        try:
            with tempfile.TemporaryDirectory(prefix="gw_qt_selftest_") as out:
                lines = []
                code = selftest.run(STATE[export]["path"], out, log=lines.append, app=app, player_kind=kind)
                report = json.loads((Path(out) / "selftest.json").read_text(encoding="utf-8"))
                shots = sorted(p.name for p in (Path(out) / "shots").glob("*.png"))
                self.assertEqual(code, 0, "\n".join(lines))
                self.assertEqual(report["failed"], [])
                self.assertGreaterEqual(len(report["checks"]), 30)
                self.assertIn(f"video player: {kind}", "\n".join(lines))
                for name in ("01_light_default.png", "02_dark_default.png", "03_light_video_floating.png", "04_dark_tabbed.png", "05_light_two_windows.png"):
                    self.assertIn(name, shots)
                    self.assertGreater((Path(out) / "shots" / name).stat().st_size, 5000)
                self.assertIn("draw_track_ms_full_30min", report["numbers"])
            self.assertEqual([t for t in threading.enumerate() if t.name in selftest.PLAYER_THREADS], [])
        finally:
            app.setStyleSheet("")
            theme.set_current(theme.LIGHT)

    def test_the_selftest_passes_writes_its_report_and_screenshots_and_leaves_no_thread(self):
        self.run_selftest("pyav", "video")

    @unittest.skipIf(_qtmm_missing(), _qtmm_missing() or "the Qt Multimedia player can be made")
    def test_the_selftest_passes_with_the_qt_multimedia_player_too(self):
        self.run_selftest("qtmm", "neon_like")

    def test_player_threads_sees_a_running_converter_qthread_and_not_a_finished_one(self):
        from PySide6.QtCore import QThread
        from gazewake_qt import selftest

        class Holder:
            pass
        holder = Holder()
        self.assertEqual(selftest.player_threads(holder), [], "no thread attribute: nothing runs")
        holder._thread = QThread()
        self.assertEqual(selftest.player_threads(holder), [], "a QThread that was never started does not run")
        holder._thread.start()
        try:
            self.assertEqual(selftest.player_threads(holder), [holder._thread], "a running QThread is found although threading.enumerate() does not list it")
        finally:
            holder._thread.quit()
            self.assertTrue(holder._thread.wait(5000))
        self.assertEqual(selftest.player_threads(holder), [], "a finished QThread does not count")

    def test_the_self_test_needs_a_zip_and_a_bad_file_is_reported_in_plain_words(self):
        from gazewake_qt import __main__ as cli
        bad = Path(STATE["tmp"].name) / "not-a-recording.zip"
        bad.write_bytes(b"this is not a zip file")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["--zip", str(bad), "--selftest", "--out-dir", str(Path(STATE["tmp"].name) / "never")]), 2)
            self.assertIn("cannot be used", err.getvalue())
            with self.assertRaises(SystemExit):
                cli.main(["--selftest"])                                  # the headless test has nobody to ask: it needs --zip (without --selftest a file dialog asks)
        self.assertFalse((Path(STATE["tmp"].name) / "never").exists(), "a bad file stops before anything is written")


if __name__ == "__main__":
    unittest.main(verbosity=2)
