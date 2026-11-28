"""Tests of the Qt Multimedia player (gazewake_qt/qt_player.py and qt_device.py): is it frame exact without PyAV at run time?

Everything here is made up: small clips that PyAV encodes in a throw-away folder (PyAV is the clip maker and the oracle ONLY; the player under test does not use it),
inside made-up export zips from tests/synthetic.py. Each delivered picture is checked three ways against the sequential-decode oracle: the number written in the
picture, the nearest oracle frame, and the size of the pixel difference (Qt converts YUV to RGB by its own path, so a byte-for-byte hash is NOT expected to match).

Which tests run depends on what is installed, so the normal standard-library suite stays green:
  * the matching rule needs PySide6 (the module imports QtMultimedia) but no video: skipped without PySide6;
  * everything else needs PySide6 with QtMultimedia, PyAV (clip maker and oracle) and a working FFmpeg backend: skipped without them;
  * the tests on the public sample recordings (PublicSampleGate and one mutation proof) need the environment variable GAZEWAKE_SAMPLE_ZIP_DIR, the folder that holds
    simple.zip, audiovisual.zip, PLR.zip, simple1-*.zip and simple2-*.zip (also in the sub-folders osf_simple, osf_more, osf_work); they are read only, re-packed into
    a temporary folder that is removed, and never copied into the repository.
No test sleeps or checks a wall-clock threshold: they wait on signals and conditions with a timeout that only bounds a failure (8 to 12 seconds on the new tests,
so that a broken player fails within seconds). Qt chooses hardware or software decoding once per process: what depends on it runs in a child process
(DecodingPolicy, AccuracyGate, PublicSampleGate; the gate is gazewake_qt/qt_bench.py, quick mode).
The classes FailuresOfTheIndependentCheck and WarningsAndUnavailablePictures hold the tests of the failures that the independent check of the previous round found
(the first one injects a late pause of Qt: `laggy_qt` says what it models, and it is deterministic, alone as well as in the whole file);
GateChecksCanFail holds the mutation proofs of the content check.
OpenGopClip checks that the recipe `open_gop_like` of gazewake_qt/qt_clips.py really writes an open GOP; DecodingPolicy runs that clip, an H.265 clip (recipe
`hevc_like`, skipped when this PyAV has no libx265) and clips with patched indexes through the player, each in a child process.
Run (default Python, everything skips):   python -I -B -X utf8 tests/test_qt_decoder.py
Run (the virtual environment of the spike):   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_qt_decoder.py
"""
import contextlib
import hashlib
import unittest.mock as mock
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import av  # noqa: F401
    HAVE_AV = True
except ImportError:
    HAVE_AV = False
try:
    from PySide6 import QtMultimedia  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

STATE: dict = {}
SPECS = {                                       # a pathological clip (B-frames and a varying frame rate), one with an odd row stride, one plain
    "t_vfr": dict(w=320, h=240, n=240, gop=25, b=2, seed=11, noise=30),
    "t_odd": dict(w=322, h=242, n=90, gop=20, b=2, seed=13, noise=20),
    "t_cfr": dict(w=320, h=240, n=90, gop=30, b=0, seed=None, noise=20),
    "t_aac": dict(w=160, h=120, n=90, gop=30, b=2, seed=17, noise=10, audio=True),
    "t_aac44": dict(w=160, h=120, n=90, gop=30, b=0, seed=None, noise=10, audio=True, audio_rate=44100),      # what the study's recordings have: mono AAC at 44.1 kHz
    "t_late": dict(w=160, h=120, n=90, gop=30, b=2, seed=19, noise=10, first_pts_ms=1000.0),      # the video track starts at 1 s; the frame table starts at 0
}


def qt_app():
    from gazewake_qt import appearance
    appearance.prepare_offscreen()
    return appearance.make_app()


def setUpModule():
    home = tempfile.TemporaryDirectory(prefix="gw_qtdec_home_")
    unittest.addModuleCleanup(home.cleanup)
    env = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": home.name})             # nothing of these tests reaches the person's own folder (marks, time shifts, features.txt)
    env.start()
    unittest.addModuleCleanup(env.stop)
    if not (HAVE_AV and HAVE_QT):
        return
    from gazewake_qt import qt_bench
    tmp = tempfile.TemporaryDirectory(prefix="gw_qtdec_")
    STATE["tmp"] = tmp
    folder = Path(tmp.name)
    STATE["folder"] = folder
    for name, spec in SPECS.items():
        qt_bench.make_clip_files(folder, name, spec)
    qt_app()
    STATE["clips"] = {}


def tearDownModule():
    if "tmp" in STATE:
        STATE["tmp"].cleanup()


def clip_of(name: str):
    """The clip (data layer + PyAV oracle), built once per name."""
    import random as _r
    from gazewake_qt import qt_bench
    if name not in STATE["clips"]:
        clip = qt_bench.Clip(STATE["folder"], name)
        clip.build_oracle(_r.Random(5))
        STATE["clips"][name] = clip
    return STATE["clips"][name]


def problems(clip, frames, wanted: int) -> list[str]:
    """What is wrong with the pictures a request delivered: exactly one picture, labelled `wanted`, carrying the number `wanted`, nearest to oracle frame `wanted`."""
    from gazewake_qt import qt_bench
    found = []
    if len(frames) != 1:
        found.append(f"{len(frames)} pictures delivered for one request")
        return found
    index, image, time_ms, _ = frames[0]
    if index != wanted:
        found.append(f"label {index}, wanted {wanted}")
    c = qt_bench.check_picture(clip, image, wanted)
    if not c["number_ok"]:
        found.append(f"the picture says it is number {c['number']}, wanted {wanted}")
    if not c["nearest_ok"]:
        found.append("a neighbouring oracle frame is nearer to the picture")
    if c["mad"] > 3.0:
        found.append(f"mean pixel difference {c['mad']:.2f} from the oracle")
    if abs(time_ms - clip.table[wanted]) > 1e-9:
        found.append("the time is not the frame table's")
    return found


def never_drop_pictures(case):
    """For tests that are about the ORDER of the first pictures after playing starts. By design the player drops a picture while playing when more than MAX_IN_FLIGHT
    are waiting for the GUI thread (counted in `stats.dropped`), which on a busy PC removes a label from the middle of a run ([31, 32, 33, 36] for [31, 32, 33, 34]:
    seen twice in 64 runs of the class or the file while another job shared the PC). Dropping is switched off for such a test, so that a gap in the labels can only come from a fault; the
    assertions on the labels stay as strict as they were."""
    from gazewake_qt import qt_player
    patch = mock.patch.object(qt_player, "MAX_IN_FLIGHT", 10 ** 6)
    patch.start()
    case.addCleanup(patch.stop)


@unittest.skipUnless(HAVE_QT, "PySide6 with QtMultimedia is not installed")
class MatchRule(unittest.TestCase):
    """A picture belongs to the frame whose table time is nearest, within a quarter of the smallest spacing; else to no frame."""

    def setUp(self):
        from gazewake_qt.qt_player import match_start
        self.match = match_start
        self.t = [0.0, 33.0, 70.0, 100.0, 140.0]

    def test_exact_and_near(self):
        for i, t in enumerate(self.t):
            self.assertEqual(self.match(self.t, t, 2.0), i)
            self.assertEqual(self.match(self.t, t + 1.9, 2.0), i)
            self.assertEqual(self.match(self.t, t - 1.9, 2.0), i)

    def test_between_two_frames_belongs_to_none_when_farther_than_the_tolerance(self):
        self.assertIsNone(self.match(self.t, 50.0, 2.0))
        self.assertIsNone(self.match(self.t, 33.0 + 2.1, 2.0))
        self.assertIsNone(self.match(self.t, -3.0, 2.0))
        self.assertIsNone(self.match(self.t, 143.0, 2.0))

    def test_the_nearer_of_two_candidates_wins(self):
        self.assertEqual(self.match(self.t, 34.5, 40.0), 1)
        self.assertEqual(self.match(self.t, 51.0, 40.0), 1)
        self.assertEqual(self.match(self.t, 52.0, 40.0), 2)

    def test_a_single_frame_table(self):
        self.assertEqual(self.match([5.0], 5.5, 1.0), 0)
        self.assertIsNone(self.match([5.0], 7.0, 1.0))

    def test_the_player_uses_a_quarter_of_the_smallest_spacing(self):
        from gazewake_qt import qt_player
        src = (ROOT / "gazewake_qt" / "qt_player.py").read_text(encoding="utf-8")
        self.assertIn("min(gaps) / 4.0", src)
        self.assertTrue(callable(qt_player.match_start))


@unittest.skipUnless(HAVE_QT, "PySide6 with QtMultimedia is not installed")
class ImageCacheRules(unittest.TestCase):
    def test_the_picture_farthest_from_the_playhead_goes_first_and_the_budget_holds(self):
        from PySide6.QtGui import QImage
        from gazewake_qt.qt_player import ImageCache
        qt_app()
        one = QImage(10, 10, QImage.Format.Format_RGB32)
        size = one.sizeInBytes()
        cache = ImageCache(size * 5)
        for i in range(8):
            cache.put(i, QImage(10, 10, QImage.Format.Format_RGB32), anchor=3)
        self.assertLessEqual(cache.bytes, size * 5)
        self.assertEqual(len(cache), 5)
        self.assertIn(3, cache)
        self.assertNotIn(0, cache)                               # 0 is farthest from 3 among the first ones kept
        cache.put(7, QImage(10, 10, QImage.Format.Format_RGB32), anchor=7)
        self.assertEqual(cache.bytes, sum(cache._d[k][1] for k in cache.indexes()))
        cache.clear()
        self.assertEqual((len(cache), cache.bytes), (0, 0))


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class ZipDevice(unittest.TestCase):
    """The read-only QIODevice over the stored video member."""

    @classmethod
    def setUpClass(cls):
        from gazewake_qt import data
        cls.rec = data.load(STATE["folder"] / "t_cfr.zip")
        with open(cls.rec.video.zip_path, "rb") as f:
            f.seek(cls.rec.video.offset)
            cls.bytes = f.read(cls.rec.video.size)

    def device(self):
        from gazewake_qt.qt_device import ZipMemberDevice
        return ZipMemberDevice(self.rec.video)

    def test_it_reads_exactly_the_member_bytes_in_place(self):
        dev = self.device()
        self.assertEqual(dev.size(), len(self.bytes))
        self.assertFalse(dev.isSequential())
        got = bytearray()
        while True:
            chunk = bytes(dev.read(7001))
            if not chunk:
                break
            got += chunk
        self.assertEqual(bytes(got), self.bytes)
        self.assertTrue(dev.atEnd())
        dev.close()

    def test_seek_then_read(self):
        dev = self.device()
        for pos in (0, 1, 4096, len(self.bytes) - 10, len(self.bytes) // 2):
            self.assertTrue(dev.seek(pos))
            self.assertEqual(bytes(dev.read(10)), self.bytes[pos:pos + 10])
            self.assertEqual(dev.pos(), min(pos + 10, len(self.bytes)))
        self.assertFalse(dev.seek(len(self.bytes) + 1))
        self.assertFalse(dev.seek(-1))
        self.assertTrue(dev.seek(len(self.bytes)))
        self.assertEqual(bytes(dev.read(10)), b"")
        dev.close()

    def test_it_is_read_only_and_the_zip_is_not_touched(self):
        zp = Path(self.rec.video.zip_path)
        before = (hashlib.sha256(zp.read_bytes()).hexdigest(), zp.stat().st_mtime_ns, sorted(os.listdir(zp.parent)))
        dev = self.device()
        self.assertEqual(dev.write(b"x"), -1)
        dev.read(100000)
        dev.close()
        after = (hashlib.sha256(zp.read_bytes()).hexdigest(), zp.stat().st_mtime_ns, sorted(os.listdir(zp.parent)))
        self.assertEqual(before, after)

    def test_a_read_that_fails_gives_nothing_and_does_not_crash(self):
        dev = self.device()
        self.assertEqual(len(bytes(dev.read(10))), 10)

        def boom(*_a):
            raise OSError("the zip went away")
        dev._file.read = boom
        with contextlib.redirect_stderr(open(os.devnull, "w")):
            data = bytes(dev.read(10))
            again = bytes(dev.read(10))
        self.assertEqual((data, again), (b"", b""))
        self.assertTrue(dev.failed)
        dev.close()
        dev.close()                                                # closing twice is harmless


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class Exactness(unittest.TestCase):
    """Frame exactness against the oracle, on a clip with B-frames and a varying frame rate (where a plain setPosition is NOT exact)."""

    NAME = "t_vfr"

    def driver(self, **options):
        from gazewake_qt import qt_bench
        d = qt_bench.Driver(clip_of(self.NAME), **options)
        self.addCleanup(d.close)
        return d

    def check_all(self, d, wanted_list, how):
        clip = clip_of(self.NAME)
        bad = []
        for wanted in wanted_list:
            frames, _ms, settled = d.run(how, wanted)
            found = problems(clip, frames, wanted) if settled else ["not settled"]
            if found:
                bad.append((wanted, found, d.errors[-2:], d.pl.stats.retries, d.pl.stats.timeouts))
        self.assertEqual(bad, [], bad[:5])

    def test_the_first_picture_after_open_is_frame_zero(self):
        d = self.driver()
        frames, _ms, settled = d.run(d.pl.seekToFrame, 0)
        self.assertTrue(settled)
        self.assertEqual(problems(clip_of(self.NAME), frames, 0), [])
        self.assertEqual(d.pl.frameCount, clip_of(self.NAME).n)

    def test_seek_to_frame_everywhere_including_next_to_key_frames(self):
        clip = clip_of(self.NAME)
        rng = random.Random(1)
        keys = clip.oracle.keys
        wanted = [0, 1, clip.n - 1, clip.n - 2]
        for k in keys:
            wanted += [i for i in (k - 1, k, k + 1) if 0 <= i < clip.n]
        wanted += [rng.randrange(clip.n) for _ in range(60)]
        rng.shuffle(wanted)
        d = self.driver()
        self.check_all(d, wanted, d.pl.seekToFrame)
        self.assertEqual(d.errors, [])

    def test_seek_to_time_first_last_between_and_out_of_range(self):
        from gazewake_qt.bench import expected_index
        clip = clip_of(self.NAME)
        table = clip.table
        times = [0.0, -50.0, -1e6, table[-1], table[-1] + 400.0, 1e7, table[10], table[10] + 0.0004, table[10] - 0.0004, (table[40] + table[41]) / 2,
                 table[41] - 1e-6, table[clip.n // 2] + 0.9 * (table[clip.n // 2 + 1] - table[clip.n // 2])]
        rng = random.Random(2)
        times += [rng.uniform(-20.0, table[-1] + 40.0) for _ in range(40)]
        d = self.driver()
        bad = []
        for t in times:
            want = expected_index(table, t)
            frames, _ms, settled = d.run(d.pl.seekToTime, t)
            found = problems(clip, frames, want) if settled else ["not settled"]
            if found:
                bad.append((t, want, found))
        self.assertEqual(bad, [], bad[:5])

    def test_steps_forward_and_back_across_key_frames_with_and_without_cache(self):
        clip = clip_of(self.NAME)
        key = clip.oracle.keys[3]
        for cache_bytes in (1, 192 * 1024 * 1024):
            d = self.driver(cache_bytes=cache_bytes)
            for step, begin in ((1, key - 8), (-1, key + 8)):
                d.run(d.pl.seekToFrame, begin)
                cur = begin
                for _ in range(16):
                    frames, _ms, settled = d.run(d.pl.step, step)
                    cur += step
                    self.assertTrue(settled)
                    self.assertEqual(problems(clip, frames, cur), [], (cache_bytes, step, cur))

    def test_a_step_past_the_ends_stays_on_the_first_and_last_picture(self):
        clip = clip_of(self.NAME)
        d = self.driver()
        frames, _ms, _ = d.run(d.pl.seekToFrame, 0)
        frames, _ms, _ = d.run(d.pl.step, -1)
        self.assertEqual(problems(clip, frames, 0), [])
        d.run(d.pl.seekToFrame, clip.n - 1)
        frames, _ms, _ = d.run(d.pl.step, 1)
        self.assertEqual(problems(clip, frames, clip.n - 1), [])

    def test_stepping_back_through_a_long_run_uses_the_cache(self):
        clip = clip_of(self.NAME)
        d = self.driver()
        d.run(d.pl.seekToFrame, 150)
        seeks0, retries0 = d.pl.stats.seeks, d.pl.stats.retries
        for want in range(149, 139, -1):
            frames, _ms, _ = d.run(d.pl.step, -1)
            self.assertEqual(problems(clip, frames, want), [])
        planned = (d.pl.stats.seeks - seeks0) - (d.pl.stats.retries - retries0)               # (a seek repeated because Qt dropped a picture on a busy PC is not a plan)
        self.assertLessEqual(planned, 1, "ten steps back should cost one seek, the rest are cache hits")

    def test_playing_delivers_only_pictures_that_carry_their_own_number(self):
        clip = clip_of(self.NAME)
        d = self.driver()
        d.run(d.pl.seekToFrame, 20)
        d.frames.clear()
        d.pl.setSpeed(2.0)
        d.pl.play()
        self.assertTrue(d.wait(lambda: len(d.frames) >= 40, 30000))
        d.pl.pause()
        self.assertTrue(d.wait(lambda: d.pl.isSettled, 10000))
        from gazewake_qt import qt_bench
        bad = [(f[0], qt_bench.check_picture(clip, f[1], f[0])["number"]) for f in d.frames if not qt_bench.check_picture(clip, f[1], f[0])["number_ok"]]
        self.assertEqual(bad, [])
        idx = [f[0] for f in d.frames]
        self.assertTrue(all(b > a for a, b in zip(idx, idx[1:])), "pictures arrive in order while playing")
        self.assertEqual(d.playing_events, [True, False])

    def test_pause_resumes_from_the_picture_that_is_shown(self):
        clip = clip_of(self.NAME)
        d = self.driver()
        d.run(d.pl.seekToFrame, 100)
        d.frames.clear()
        d.pl.play()
        self.assertTrue(d.wait(lambda: len(d.frames) >= 5, 20000))
        d.pl.pause()
        self.assertTrue(d.wait(lambda: d.pl.isSettled, 10000))
        stop = d.pl.shown
        d.frames.clear()
        d.pl.play()
        self.assertTrue(d.wait(lambda: len(d.frames) >= 3, 20000))
        d.pl.pause()
        self.assertEqual(d.frames[0][0], stop + 1, "playing on starts at the picture after the one that was shown")
        self.assertEqual(problems(clip, d.frames[:1], stop + 1), [])

    def test_open_loop_seeks_are_wrong_on_this_clip_and_closed_loop_ones_are_not(self):
        """The reason for the correction: a plain setPosition lands on another picture. (Skipped on a Qt that lands exactly on this clip.)"""
        clip = clip_of(self.NAME)
        rng = random.Random(3)
        targets = [rng.randrange(clip.n) for _ in range(80)]
        d_open = self.driver(exact=False)
        wrong_open = 0
        for t in targets:
            frames, _ms, _ = d_open.run(d_open.pl.seekToFrame, t)
            wrong_open += not (len(frames) == 1 and frames[0][0] == t)
        if wrong_open == 0:
            self.skipTest("this Qt lands exactly on every position of this clip, so the correction was not needed here")
        d_closed = self.driver()
        wrong_closed = 0
        for t in targets:
            frames, _ms, _ = d_closed.run(d_closed.pl.seekToFrame, t)
            wrong_closed += bool(problems(clip, frames, t))
        self.assertGreater(wrong_open, 0)
        self.assertEqual(wrong_closed, 0)

    def test_the_odd_stride_clip_is_exact_and_the_picture_has_the_right_size(self):
        self.NAME = "t_odd"
        clip = clip_of(self.NAME)
        d = self.driver()
        for want in (0, 5, 19, 20, 21, 44, clip.n - 1):
            frames, _ms, settled = d.run(d.pl.seekToFrame, want)
            self.assertTrue(settled)
            self.assertEqual(problems(clip, frames, want), [])
            self.assertEqual((frames[0][1].width(), frames[0][1].height()), (322, 242))

    def test_a_clip_with_constant_frame_times_and_no_b_frames(self):
        self.NAME = "t_cfr"
        clip = clip_of(self.NAME)
        d = self.driver()
        rng = random.Random(4)
        self.check_all(d, [0, clip.n - 1] + [rng.randrange(clip.n) for _ in range(40)], d.pl.seekToFrame)


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class ChecksCanFail(unittest.TestCase):
    """Mutation proof, kept in the suite: with the picture-to-frame match broken in memory, the checks of `Exactness` must see it."""

    def test_a_match_that_is_one_off_is_caught_by_the_number_in_the_picture(self):
        from gazewake_qt import qt_bench, qt_player
        clip = clip_of("t_cfr")
        original = qt_player.match_start

        def broken(times, start_ms, tol):                          # labels every picture with the next frame's number
            i = original(times, start_ms, tol)
            return None if i is None else min(i + 1, len(times) - 1)
        qt_player.match_start = broken
        try:
            d = qt_bench.Driver(clip)
            self.addCleanup(d.close)
            caught = 0
            for want in (3, 10, 30, 50, 70):
                frames, _ms, settled = d.run(d.pl.seekToFrame, want)
                caught += bool(not settled or problems(clip, frames, want))
        finally:
            qt_player.match_start = original
        self.assertGreater(caught, 0, "the checks did not notice a broken match")

    def test_an_uncorrected_seek_is_caught_where_qt_lands_on_another_picture(self):
        clip = clip_of("t_vfr")
        from gazewake_qt import qt_bench
        d = qt_bench.Driver(clip, exact=False)
        self.addCleanup(d.close)
        rng = random.Random(8)
        caught = 0
        for _ in range(60):
            want = rng.randrange(clip.n)
            frames, _ms, settled = d.run(d.pl.seekToFrame, want)
            caught += bool(not settled or problems(clip, frames, want))
        if caught == 0:
            self.skipTest("this Qt lands exactly on this clip")
        self.assertGreater(caught, 0)


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class NeverAnotherPicture(unittest.TestCase):
    def test_a_picture_that_matches_no_frame_is_reported_and_not_shown(self):
        """The table says frame 5 is 9 ms later than the video says: the picture arrives, belongs to no frame, and is counted, reported and never shown."""
        from gazewake_qt import qt_bench
        from gazewake_qt.qt_player import QtMultimediaPlayer
        clip = clip_of("t_vfr")
        table = list(clip.table)
        table[5] += 9.0
        self.assertTrue(table[4] < table[5] < table[6])
        d = qt_bench.Driver.__new__(qt_bench.Driver)
        d.app, d.clip, d.frames, d.errors, d.settled, d.finished, d.playing_events = qt_app(), clip, [], [], 0, 0, []
        d.pl = QtMultimediaPlayer(clip.rec.video, table)
        d.pl.frameReady.connect(lambda i, img, ms: d.frames.append((i, img, ms, 0.0)))
        d.pl.errorOccurred.connect(d.errors.append)
        d.pl.settled.connect(lambda i: setattr(d, "settled", d.settled + 1))
        self.assertTrue(d.wait(lambda: d.pl.ready, 20000))
        self.addCleanup(d.close)
        frames, _ms, settled = d.run(d.pl.seekToFrame, 5)
        self.assertTrue(settled)
        self.assertEqual([f[0] for f in frames], [], "frame 5 must not be shown, and no other picture may take its place")
        self.assertGreater(d.pl.stats.unmatched, 0)
        self.assertTrue(any("belongs to no frame" in e for e in d.errors), d.errors)
        self.assertTrue(any("could not be shown" in e for e in d.errors), d.errors)
        frames, _ms, settled = d.run(d.pl.seekToFrame, 6)                 # the player is not stuck: the next frame is fine
        self.assertEqual(problems(clip, frames, 6), [])

    def test_a_video_track_that_starts_at_one_second_is_normalised_by_qt_so_no_offset_is_needed(self):
        from gazewake_qt import qt_bench
        clip = clip_of("t_late")
        d = qt_bench.Driver(clip)
        self.addCleanup(d.close)
        self.assertEqual(d.pl._off_ms, 0.0, "Qt reports the first picture at 0, as the frame table does")
        for want in (0, 1, 33, 60, clip.n - 1):
            frames, _ms, settled = d.run(d.pl.seekToFrame, want)
            self.assertTrue(settled)
            self.assertEqual(problems(clip, frames, want), [], want)

    def test_a_video_that_starts_later_than_the_table_gets_an_offset(self):
        """A table that is 40 ms behind the video track (the first picture does not match frame 0): the first picture sets the offset, then every picture matches."""
        from gazewake_qt import qt_bench
        from gazewake_qt.qt_player import QtMultimediaPlayer
        clip = clip_of("t_cfr")
        table = [t - 40.0 for t in clip.table]
        d = qt_bench.Driver.__new__(qt_bench.Driver)
        d.app, d.clip, d.frames, d.errors, d.settled, d.finished, d.playing_events = qt_app(), clip, [], [], 0, 0, []
        d.pl = QtMultimediaPlayer(clip.rec.video, table)
        d.pl.frameReady.connect(lambda i, img, ms: d.frames.append((i, img, ms, 0.0)))
        d.pl.errorOccurred.connect(d.errors.append)
        d.pl.settled.connect(lambda i: setattr(d, "settled", d.settled + 1))
        self.assertTrue(d.wait(lambda: d.pl.ready, 20000))
        self.addCleanup(d.close)
        for want in (0, 7, 40, 89):
            frames, _ms, settled = d.run(d.pl.seekToFrame, want)
            self.assertTrue(settled)
            self.assertEqual([f[0] for f in frames], [want])
            from gazewake_qt import qt_bench as qb
            self.assertTrue(qb.check_picture(clip, frames[0][1], want)["number_ok"])
        self.assertEqual(d.errors, [])
        self.assertAlmostEqual(d.pl._off_ms, 40.0, places=2)


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class ScrubbingAndTheEnd(unittest.TestCase):
    def driver(self, name="t_vfr", **options):
        from gazewake_qt import qt_bench
        d = qt_bench.Driver(clip_of(name), **options)
        self.addCleanup(d.close)
        return d

    def test_many_requests_at_once_the_last_one_wins_and_nothing_is_mislabelled(self):
        clip = clip_of("t_vfr")
        d = self.driver()
        rng = random.Random(6)
        targets = [rng.randrange(clip.n) for _ in range(300)]
        before = d.settled
        d.frames.clear()
        for t in targets:
            d.pl.seekToFrame(t)
        self.assertTrue(d.wait(lambda: d.settled > before and d.pl.shown == targets[-1], 30000))
        self.assertEqual(d.pl.shown, targets[-1])
        self.assertEqual(d.frames[-1][0], targets[-1])
        self.assertGreaterEqual(len(d.frames), 2, "the request that was in progress is finished and shown, then the newest")
        self.assertEqual(problems(clip, d.frames[-1:], targets[-1]), [])
        self.assertLess(d.pl.stats.seeks, len(targets) // 4, "requests that a later request replaces must not each cost a seek")
        for f in d.frames:
            self.assertIn(f[0], set(targets))
            self.assertEqual(problems(clip, [f], f[0]), [])
        self.assertEqual(d.errors, [])

    def test_a_request_in_progress_is_finished_and_shown_before_the_newest_one_is_served(self):
        """Live scrubbing: while Qt is on its way to picture 150, requests for 160 and 200 arrive; 160 is dropped (the last request wins), 150 is shown, then 200."""
        clip = clip_of("t_vfr")
        d = self.driver()
        d.run(d.pl.seekToFrame, 10)
        d.pl.cache.clear()
        before = d.settled
        d.frames.clear()
        d.pl.seekToFrame(150)
        d.pl.seekToFrame(160)
        d.pl.seekToFrame(200)
        self.assertTrue(d.wait(lambda: d.settled > before and d.pl.shown == 200, 30000))
        self.assertEqual([f[0] for f in d.frames], [150, 200])
        for f in d.frames:
            self.assertEqual(problems(clip, [f], f[0]), [])

    def test_planning_does_not_wait_for_ever_for_pictures_that_never_come_back(self):
        """A hung or dead converter would leave pictures 'on their way' for ever: after GATE_TIMEOUT_MS planning goes on without them."""
        from gazewake_qt import qt_player
        clip = clip_of("t_cfr")
        with mock.patch.object(qt_player, "GATE_TIMEOUT_MS", 150):
            d = self.driver("t_cfr")
            d.run(d.pl.seekToFrame, 5)
            d.pl._jobs_pending = 3                                         # three pictures that will never return
            frames, _ms, settled = d.run(d.pl.seekToFrame, 60)
            self.assertTrue(settled)
            self.assertEqual(problems(clip, frames, 60), [])
            self.assertEqual(d.pl.stats.gate_timeouts, 1)

    def test_requests_arriving_while_pictures_are_arriving(self):
        from PySide6.QtCore import QEventLoop, QTimer
        clip = clip_of("t_vfr")
        d = self.driver()
        rng = random.Random(7)
        state = {"n": 0, "last": None}
        loop, timer = QEventLoop(), QTimer()
        timer.setInterval(1)

        def fire():
            if state["n"] >= 150:
                loop.quit()
                return
            state["n"] += 1
            state["last"] = rng.randrange(clip.n)
            d.pl.seekToFrame(state["last"])
        timer.timeout.connect(fire)
        d.frames.clear()
        timer.start()
        loop.exec()
        timer.stop()
        self.assertTrue(d.wait(lambda: d.pl.isSettled and d.pl.shown == state["last"], 30000))
        for f in d.frames:
            self.assertEqual(problems(clip, [f], f[0]), [])
        self.assertEqual(d.pl.shown, state["last"])

    def test_playing_to_the_end_shows_the_last_picture_then_finishes_and_plays_again_from_the_start(self):
        clip = clip_of("t_cfr")
        d = self.driver("t_cfr")
        d.run(d.pl.seekToFrame, clip.n - 8)
        d.frames.clear()
        d.pl.setSpeed(2.0)
        d.pl.play()
        self.assertTrue(d.wait(lambda: d.finished > 0, 30000))
        self.assertTrue(d.wait(lambda: d.pl.isSettled, 10000))
        self.assertEqual(d.finished, 1)
        self.assertEqual(d.pl.shown, clip.n - 1)
        self.assertEqual([f[0] for f in d.frames][-1], clip.n - 1)
        self.assertEqual(d.playing_events, [True, False])
        self.assertFalse(d.pl.playing)
        d.frames.clear()
        d.pl.play()
        self.assertTrue(d.wait(lambda: len(d.frames) >= 3, 20000))
        d.pl.pause()
        self.assertEqual(d.frames[0][0], 0, "play at the end starts again from the first picture")
        self.assertTrue(d.wait(lambda: d.pl.isSettled, 10000))
        frames, _ms, settled = d.run(d.pl.seekToFrame, clip.n - 1)         # a seek after the end still works (Qt is stopped there)
        self.assertEqual(problems(clip, frames, clip.n - 1), [])

    def test_a_looping_player_wraps_without_finishing(self):
        clip = clip_of("t_cfr")
        d = self.driver("t_cfr", loop=True)
        d.run(d.pl.seekToFrame, clip.n - 6)
        d.frames.clear()
        d.pl.setSpeed(2.0)
        d.pl.play()
        self.assertTrue(d.wait(lambda: any(f[0] < 3 for f in d.frames[3:]), 30000))
        d.pl.pause()
        self.assertTrue(d.wait(lambda: d.pl.isSettled, 10000))
        self.assertEqual(d.finished, 0)

    def test_a_looping_player_that_stands_on_the_last_picture_plays_on_from_the_start(self):
        """Playing on passes over pictures that were shown before; after the wrap of a loop the numbers are LOWER than the shown one and must be shown."""
        never_drop_pictures(self)
        clip = clip_of("t_cfr")
        d = self.driver("t_cfr", loop=True)
        d.run(d.pl.seekToFrame, clip.n - 1)
        d.frames.clear()
        d.pl.setSpeed(2.0)
        d.pl.play()
        got = d.wait(lambda: len(d.frames) >= 4, 8000)
        d.pl.pause()
        labels = [f[0] for f in d.frames]
        self.assertTrue(got, f"nothing was shown after the wrap of the loop: {labels}")
        self.assertEqual(labels[:3], [0, 1, 2])
        self.assertEqual(d.finished, 0)

    def test_open_use_close_cycles_do_not_leak_threads_or_handles(self):
        from gazewake_qt import qt_bench
        clip = clip_of("t_cfr")
        if not qt_bench.process_counts():
            self.skipTest("thread and handle counts are read on Windows only")

        def cycle():
            d = qt_bench.Driver(clip)
            d.run(d.pl.seekToFrame, 30)
            d.pl.play()
            d.wait(lambda: len(d.frames) > 4, 20000)
            d.close()
        for _ in range(3):
            cycle()                                                      # warm up: Qt's own pools and plugins start once
        d0 = qt_bench.Driver(clip)
        d0.close()
        base = qt_bench.process_counts()
        for _ in range(8):
            cycle()
        d = qt_bench.Driver(clip)
        d.close()
        self.assertTrue(d.wait(lambda: qt_bench.process_counts()["threads"] <= base["threads"] + 2, 15000), (base, qt_bench.process_counts()))
        after = qt_bench.process_counts()
        self.assertLessEqual(after["handles"], base["handles"] + 40, (base, after))

    def test_closing_twice_and_commands_after_close_are_harmless(self):
        d = self.driver()
        d.pl.close()
        d.pl.close()
        d.pl.seekToFrame(3)
        d.pl.step(1)
        d.pl.play()
        d.pl.pause()
        d.pl.setSpeed(2.0)
        d.pl.refresh()

    def test_a_speed_out_of_range_is_reported_and_ignored(self):
        d = self.driver()
        d.pl.setSpeed(4.0)
        d.pl.setSpeed(0.1)
        self.assertEqual(len(d.errors), 2)
        self.assertEqual(d.pl.speed, 1.0)
        d.pl.setSpeed(0.25)
        self.assertEqual(d.pl.speed, 0.25)

    def test_the_zip_is_never_modified_by_playing_it(self):
        zp = STATE["folder"] / "t_vfr.zip"
        before = (hashlib.sha256(zp.read_bytes()).hexdigest(), zp.stat().st_mtime_ns, sorted(os.listdir(zp.parent)))
        d = self.driver()
        for t in (10, 100, 5):
            d.run(d.pl.seekToFrame, t)
        d.pl.play()
        d.wait(lambda: len(d.frames) > 10, 20000)
        d.close()
        after = (hashlib.sha256(zp.read_bytes()).hexdigest(), zp.stat().st_mtime_ns, sorted(os.listdir(zp.parent)))
        self.assertEqual(before, after)


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class AudioAndTheWindow(unittest.TestCase):
    def test_a_clip_with_an_aac_track_and_a_muted_output_starts_and_stays_exact(self):
        from gazewake_qt import qt_bench
        clip = clip_of("t_aac")
        d = qt_bench.Driver(clip, audio="muted")
        self.addCleanup(d.close)
        if not d.pl.media_player.hasAudio():
            self.skipTest("this Qt cannot decode the AAC track here")
        self.assertTrue(d.pl.audio_output.isMuted())
        rng = random.Random(9)
        for want in [0, clip.n - 1] + [rng.randrange(clip.n) for _ in range(20)]:
            frames, _ms, settled = d.run(d.pl.seekToFrame, want)
            self.assertTrue(settled)
            self.assertEqual(problems(clip, frames, want), [], want)
        for step, begin in ((1, 30), (-1, 60)):
            d.run(d.pl.seekToFrame, begin)
            cur = begin
            for _ in range(10):
                frames, _ms, _ = d.run(d.pl.step, step)
                cur += step
                self.assertEqual(problems(clip, frames, cur), [], cur)
        d.frames.clear()
        d.pl.play()
        self.assertTrue(d.wait(lambda: len(d.frames) >= 15, 30000))
        d.pl.pause()
        self.assertTrue(d.wait(lambda: d.pl.isSettled, 10000))
        self.assertEqual(d.errors, [])

    def test_the_controller_and_a_video_view_work_with_this_player(self):
        """The prototype's Controller and VideoView take this player in place of the PyAV one (same signals, same methods)."""
        from gazewake_qt import data, theme
        from gazewake_qt.controller import Controller
        from gazewake_qt.qt_player import QtMultimediaPlayer
        from gazewake_qt.video_view import VideoView
        app = qt_app()
        from PySide6.QtCore import QEventLoop, QTimer

        def wait(pred, ms=20000):
            loop, timer = QEventLoop(), QTimer()
            timer.setInterval(1)
            import time
            t0 = time.perf_counter()
            timer.timeout.connect(lambda: loop.quit() if pred() or (time.perf_counter() - t0) * 1000 > ms else None)
            timer.start()
            loop.exec()
            timer.stop()
            return pred()
        rec = data.load(STATE["folder"] / "t_vfr.zip")
        player = QtMultimediaPlayer.from_recording(rec)
        ctl = Controller(rec, player=player)
        view = VideoView(ctl)
        self.addCleanup(lambda: (ctl.close(), wait(lambda: player.isReleased, 30000)))
        seen, settled = [], []
        ctl.frameShown.connect(lambda i, img, ms: seen.append(i))
        player.settled.connect(lambda i: settled.append(i))
        ctl.seek_frame(0)
        self.assertTrue(wait(lambda: view.frame_index == 0 and view.image is not None))
        ctl.seek_frame(77)
        self.assertTrue(wait(lambda: view.frame_index == 77))
        ctl.step(-1)
        self.assertTrue(wait(lambda: view.frame_index == 76))
        ctl.seek_time(rec.frame_ms[120] + 1.0)
        self.assertTrue(wait(lambda: view.frame_index == 120))
        self.assertEqual(ctl.frame_index, 120)
        ctl.play()
        self.assertTrue(wait(lambda: ctl.playing and view.frame_index > 125))
        ctl.pause()
        self.assertTrue(wait(lambda: not ctl.playing))
        self.assertGreater(player.core.stats.converted, 0)
        self.assertEqual((player.dropped, player.emitted > 0), (player.stats.dropped, True))
        self.assertEqual(player.frameCount, rec.n_frames)
        self.assertAlmostEqual(player.durationMs, player.core._table.duration_ms)
        view.grab()                                                       # painting the picture works


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class AudioOutputs(unittest.TestCase):
    """What the Qt Multimedia player does with the sound of a video (the recordings of the study have one mono AAC track, 44.1 kHz). Offscreen nothing can be HEARD (and nothing
    here may be: a test that unmutes an output sets its volume to 0 before the video starts), so this is about the objects: is there an output, is it muted, does closing delete
    it. The program itself never asks for sound: `player_factory.make_player` and the window pass no `audio` option and the default is "off"."""

    def facts(self, name: str, **options):
        from gazewake_qt import qt_bench
        d = qt_bench.Driver(qt_bench.Clip(STATE["folder"], name), **options)
        self.addCleanup(d.close)
        return d

    def test_the_program_makes_no_audio_output_so_nothing_is_ever_heard(self):
        from gazewake_qt import data, player_factory
        rec = data.load(STATE["folder"] / "t_aac44.zip")
        p = player_factory.make_player("qtmm", rec)
        self.addCleanup(lambda: (p.close(), self.assertTrue(p.isReleased)))
        self.assertIsNone(p.audio_output, "the factory passes no `audio` option and the default is 'off'")
        self.assertIsNone(p.media_player.audioOutput())

    def test_a_video_with_a_sound_track_still_has_none_attached_by_default(self):
        d = self.facts("t_aac44")
        self.assertTrue(d.pl.media_player.hasAudio(), "the clip has its sound track (AAC, mono, 44.1 kHz)")
        self.assertEqual(len(d.pl.media_player.audioTracks()), 1)
        self.assertIsNone(d.pl.audio_output)
        self.assertIsNone(d.pl.media_player.audioOutput(), "with no output attached the sound track is not played")

    def test_a_muted_output_exists_and_stays_muted_at_every_speed_and_through_seeks_steps_and_play(self):
        for name in ("t_aac", "t_aac44"):                                              # 48 kHz and 44.1 kHz
            d = self.facts(name, audio="muted")
            out = d.pl.audio_output
            self.assertIsNotNone(out)
            self.assertIs(d.pl.media_player.audioOutput(), out)
            self.assertTrue(out.isMuted(), name)
            for speed in (0.25, 0.5, 1.0, 1.5, 2.0, 1.0):
                d.pl.setSpeed(speed)
                self.assertTrue(out.isMuted(), (name, speed))
            clip = clip_of(name)
            for want in (0, 40, 10, clip.n - 1, 11):                                    # (seeks make runs forward at 16x: the output is muted for those too)
                frames, _ms, settled = d.run(d.pl.seekToFrame, want)
                self.assertTrue(settled)
                self.assertEqual(problems(clip, frames, want), [], (name, want))
                self.assertTrue(out.isMuted(), (name, want))
            d.run(d.pl.step, -1)
            d.pl.setSpeed(2.0)
            d.frames.clear()
            d.pl.play()
            self.assertTrue(d.wait(lambda: len(d.frames) >= 10, 30000))
            d.pl.pause()
            self.assertTrue(d.wait(lambda: d.pl.isSettled, 10000))
            self.assertTrue(out.isMuted(), name)
            self.assertEqual(d.errors, [], name)

    def test_with_sound_on_the_player_itself_never_mutes_the_output_at_other_speeds_or_during_runs_forward(self):
        """DOCUMENTS what the code does, so that nobody believes otherwise: `audio="on"` is not used by the program; if it were, the output would be audible at 0.25x and 2x
        (pitch changed) and in the 16x runs forward that every seek and step makes. Nothing is heard here: the volume is set to 0 at once."""
        from gazewake_qt import data, qt_player
        rec = data.load(STATE["folder"] / "t_aac44.zip")
        p = qt_player.QtMultimediaPlayer.from_recording(rec, audio="on")
        p.audio_output.setVolume(0.0)
        self.addCleanup(lambda: (p.close(), self.assertTrue(p.isReleased)))
        out = p.audio_output
        self.assertFalse(out.isMuted())
        self.assertTrue(self.wait(p, lambda: p.ready))
        for speed in (0.25, 1.0, 2.0):
            p.setSpeed(speed)
            self.assertFalse(out.isMuted(), speed)
        self.assertEqual(out.volume(), 0.0)
        runs = p.stats.nudges
        p.seekToFrame(60)
        self.assertTrue(self.wait(p, lambda: p.isSettled))
        self.assertGreater(p.stats.nudges + p.stats.seeks, runs, "the seek moved Qt")
        self.assertFalse(out.isMuted(), "the player does not mute the output while it runs forward to the picture")
        self.assertEqual(out.volume(), 0.0)

    def test_an_output_is_made_for_a_video_without_sound_too_when_one_is_asked_for(self):
        d = self.facts("t_cfr", audio="muted")
        self.assertFalse(d.pl.media_player.hasAudio(), "this clip has no sound track")
        self.assertIsNotNone(d.pl.audio_output, "the output is made by the constructor, before anything is known about the video")
        self.assertTrue(d.pl.audio_output.isMuted())
        none = self.facts("t_cfr")
        self.assertIsNone(none.pl.audio_output, "no output without being asked: this is what the program does")

    def test_closing_deletes_the_audio_output_and_the_qt_player(self):
        import shiboken6
        from gazewake_qt import data, qt_player
        for mode in ("muted", "on"):
            rec = data.load(STATE["folder"] / "t_aac44.zip")
            p = qt_player.QtMultimediaPlayer.from_recording(rec, audio=mode)
            out, mp = p.audio_output, p.media_player
            out.setVolume(0.0)
            self.assertTrue(self.wait(p, lambda: p.ready))
            self.assertTrue(shiboken6.isValid(out) and shiboken6.isValid(mp))
            p.close()
            self.assertTrue(p.isReleased, mode)
            self.assertTrue(self.wait(p, lambda: not shiboken6.isValid(out) and not shiboken6.isValid(mp)), f"{mode}: the output and the Qt player must be deleted when close() has returned")

    def wait(self, player, condition, timeout_ms: float = 20000.0) -> bool:
        import qt_long_helpers
        return qt_long_helpers.wait_until(qt_app(), condition, timeout_ms / 1000.0)


@unittest.skipUnless(HAVE_QT, "PySide6 with QtMultimedia is not installed")
class DecodingChoice(unittest.TestCase):
    def test_configure_decoding_sets_the_variable_qt_reads(self):
        from gazewake_qt import qt_player
        old = os.environ.get("QT_FFMPEG_DECODING_HW_DEVICE_TYPES")
        try:
            self.assertEqual(qt_player.configure_decoding(False), "software")
            self.assertEqual(os.environ["QT_FFMPEG_DECODING_HW_DEVICE_TYPES"], "none")
            self.assertEqual(qt_player.configure_decoding(True), "default")
            self.assertNotIn("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", os.environ)
            self.assertEqual(qt_player.configure_decoding(None), "default")
        finally:
            if old is None:
                os.environ.pop("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", None)
            else:
                os.environ["QT_FFMPEG_DECODING_HW_DEVICE_TYPES"] = old

    def test_the_runtime_modules_do_not_import_pyav(self):
        for name in ("qt_player.py", "qt_device.py"):
            tree = (ROOT / "gazewake_qt" / name).read_text(encoding="utf-8")
            self.assertNotRegex(tree, r"^\s*(import av\b|from av\b)", name)


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class WhenQtDropsPictures(unittest.TestCase):
    """On a busy PC Qt drops pictures that are late, which at 16x is any picture (measured: a run forward under 14 busy processes skipped picture 51 again and
    again). The injection below models that deterministically: the wanted picture is not delivered while the player runs faster than 6x."""

    def dropping_player_class(self):
        from gazewake_qt import qt_player
        original = qt_player.QtMultimediaPlayer._on_video_frame

        def dropping(player, frame):
            want = getattr(player, "_test_drop", None)
            if want is not None and frame.isValid() and frame.startTime() >= 0 and player.media_player.playbackRate() > 6.0:
                idx = qt_player.match_start(player._table.t, frame.startTime() / 1000.0 - player._off_ms, player._tol_ms)
                if idx == want:
                    player._test_drops = getattr(player, "_test_drops", 0) + 1
                    return
            return original(player, frame)
        return mock.patch.object(qt_player.QtMultimediaPlayer, "_on_video_frame", dropping)

    def step_into_the_drop(self, rates=None):
        from gazewake_qt import qt_bench, qt_player
        clip = clip_of("t_cfr")
        patches = [self.dropping_player_class()]
        if rates is not None:
            patches.append(mock.patch.object(qt_player, "NUDGE_RATES", rates))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        d = qt_bench.Driver(clip)
        self.addCleanup(d.close)
        d.run(d.pl.seekToFrame, 40)
        d.pl.cache.clear()                                              # picture 50 is not at hand, and it lies a few pictures ahead of the decoder: a run forward
        d.pl._test_drop = 50
        frames, _ms, settled = d.run(d.pl.seekToFrame, 50)
        return clip, d, frames, settled

    def test_a_picture_that_is_dropped_on_the_fast_run_is_repaired_by_a_slower_one(self):
        clip, d, frames, settled = self.step_into_the_drop()
        self.assertTrue(settled)
        self.assertEqual(problems(clip, frames, 50), [], d.errors)
        self.assertGreaterEqual(getattr(d.pl, "_test_drops", 0), 1, "the injection did not drop anything")
        self.assertGreaterEqual(d.pl.stats.nudge_skips, 1)
        self.assertGreaterEqual(d.pl._nudge_level, 1, "after a skip the next run forward is slower")

    def test_the_same_drop_fails_when_the_player_never_slows_down(self):
        clip, d, frames, settled = self.step_into_the_drop(rates=(16.0,))
        self.assertTrue(settled)
        self.assertEqual([f[0] for f in frames], [], "no picture may be shown in place of the one that never arrives")
        self.assertTrue(any("could not be shown" in e for e in d.errors), d.errors)
        self.assertGreaterEqual(d.pl.stats.nudge_skips, 2)


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class StalePicturesAtTheEnd(unittest.TestCase):
    """A picture of the run that just ended may still be on its way when playing starts again (seen on a busy PC: the second run began with picture 87)."""

    def play_to_the_end(self, d, clip):
        d.run(d.pl.seekToFrame, clip.n - 6)
        d.pl.setSpeed(2.0)
        f0 = d.finished
        d.pl.play()
        self.assertTrue(d.wait(lambda: d.finished > f0, 30000))
        self.assertTrue(d.wait(lambda: d.pl.isSettled, 10000))
        self.assertEqual(d.pl.shown, clip.n - 1)

    def play_again_with_a_late_picture(self, force_old_behaviour: bool):
        from PySide6.QtGui import QImage
        from gazewake_qt import qt_bench
        clip = clip_of("t_cfr")
        d = qt_bench.Driver(clip)
        self.addCleanup(d.close)
        self.play_to_the_end(d, clip)
        if force_old_behaviour:
            d.pl._at_end = False                                       # the player as it was before it restarted by a seek
        d.frames.clear()
        d.pl.play()
        if force_old_behaviour:
            d.pl._discard_upto = -1                                    # (and without the guard that passes over pictures up to the shown one, which came later: it also stops this hazard)
        late = QImage(8, 8, QImage.Format.Format_RGB32)
        d.pl._hop.emit(clip.n - 2, late, clip.table[clip.n - 2], clip.table[clip.n - 1], False)       # the old run's picture, arriving after play() was called
        self.assertTrue(d.wait(lambda: len(d.frames) >= (1 if force_old_behaviour else 3), 20000))        # (the control only needs the first picture)
        d.pl.pause()
        self.assertTrue(d.wait(lambda: d.pl.isSettled, 10000))
        return clip, d

    def test_playing_again_at_the_end_starts_with_the_first_picture_whatever_is_still_on_its_way(self):
        clip, d = self.play_again_with_a_late_picture(False)
        self.assertEqual(d.frames[0][0], 0)
        self.assertEqual(problems(clip, d.frames[:1], 0), [])

    def test_after_the_end_a_seek_to_a_picture_then_play_goes_on_from_that_picture_not_from_the_start(self):
        from gazewake_qt import qt_bench
        clip = clip_of("t_cfr")
        d = qt_bench.Driver(clip)
        self.addCleanup(d.close)
        self.play_to_the_end(d, clip)
        frames, _ms, settled = d.run(d.pl.seekToFrame, 30)               # a picture that is still in the cache: Qt itself stays stopped at the end
        self.assertEqual(problems(clip, frames, 30), [])
        d.frames.clear()
        d.pl.setSpeed(1.0)
        d.pl.play()
        self.assertTrue(d.wait(lambda: len(d.frames) >= 3, 20000))
        d.pl.pause()
        self.assertTrue(d.wait(lambda: d.pl.isSettled, 10000))
        got = [f[0] for f in d.frames][:3]
        self.assertEqual(got[0], 31, "playing goes on with the picture after the one that was shown")
        self.assertTrue(got[0] < got[1] < got[2], got)

    def test_without_the_restart_by_a_seek_the_late_picture_would_be_shown(self):
        clip, d = self.play_again_with_a_late_picture(True)
        self.assertEqual(d.frames[0][0], clip.n - 2, "the hazard is real: this is what the restart by a seek prevents")


SHUTDOWN_SCRIPT = r"""
import faulthandler, os, sys
faulthandler.dump_traceback_later(120, exit=True)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[1] + "/tests")
from pathlib import Path
from PySide6.QtCore import QTimer
from gazewake_qt import qt_bench
clip = qt_bench.Clip(Path(sys.argv[2]).parent, Path(sys.argv[2]).stem)
d = qt_bench.Driver(clip)
d.run(d.pl.seekToFrame, 20)
d.pl.play()
d.wait(lambda: len(d.frames) > 5, 20000)
mode = sys.argv[3]
if mode == "close_then_exit":
    d.pl.close()
elif mode == "close_inside_a_slot":
    QTimer.singleShot(0, lambda: (d.pl.close(), d.app.quit()))
    d.app.exec()
elif mode == "quit_without_close":
    QTimer.singleShot(20, d.app.quit)
    d.app.exec()
print("OK", mode, d.pl.isReleased)
sys.exit(0)
"""


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class ShutdownPaths(unittest.TestCase):
    def test_every_way_of_ending_a_process_that_is_playing_exits_cleanly(self):
        """Closing and leaving at once, closing inside a slot, and quitting without closing at all, each twice (a crash or hang at exit showed up in 1 run of 3 before)."""
        for mode in ("close_then_exit", "close_inside_a_slot", "quit_without_close"):
            for attempt in range(2):
                done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", SHUTDOWN_SCRIPT, str(ROOT), str(STATE["folder"] / "t_cfr.zip"), mode],
                                      capture_output=True, text=True, timeout=180, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
                self.assertEqual(done.returncode, 0, f"{mode} #{attempt}: {done.stdout[-300:]} {done.stderr[-1200:]}")
                self.assertIn("OK " + mode + " True", done.stdout, mode)


NO_PYAV_SCRIPT = r"""
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.modules["av"] = None                                   # `import av` now raises ImportError, as on a PC where PyAV is not installed
sys.path.insert(0, sys.argv[1])
from gazewake_qt import data, player
assert player.av is None, "PyAV was importable"
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QGuiApplication
from gazewake_qt.qt_player import QtMultimediaPlayer
app = QGuiApplication([])
rec = data.load(sys.argv[2])
pl = QtMultimediaPlayer.from_recording(rec)
got, state = [], {"settled": 0}
pl.frameReady.connect(lambda i, img, t: got.append((i, img.width(), img.height())))
pl.settled.connect(lambda i: (state.update(settled=state["settled"] + 1), loop.quit()))
loop = QEventLoop()
QTimer.singleShot(60000, loop.quit)                        # only bounds a failure
pl.seekToFrame(37)
loop.exec()
assert state["settled"] == 1 and [g[0] for g in got] == [37], (state, got)
pl.step(-1)
loop.exec()
assert [g[0] for g in got] == [37, 36], got
pl.close()
print("OK", got)
"""


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class WithoutPyAV(unittest.TestCase):
    def test_a_process_in_which_pyav_cannot_be_imported_still_seeks_and_steps_exactly(self):
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", NO_PYAV_SCRIPT, str(ROOT), str(STATE["folder"] / "t_cfr.zip")],
                              capture_output=True, text=True, timeout=180, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        self.assertEqual(done.returncode, 0, done.stdout[-500:] + done.stderr[-1500:])
        self.assertIn("OK", done.stdout)


def recipe_clip(key: str, recipe: str, width: int, height: int, n: int, seed: int = 1):
    """A clip of one of the recipes of gazewake_qt/qt_clips.py (neon_like, cloud_like), made once per key, with its oracle."""
    from gazewake_qt import qt_bench, qt_clips
    if key not in STATE["clips"]:
        qt_clips.make_recipe(STATE["folder"], recipe, n=n, width=width, height=height, seed=seed, file_name=key)
        clip = qt_bench.Clip(STATE["folder"], key)
        clip.build_oracle(random.Random(5))
        STATE["clips"][key] = clip
    return STATE["clips"][key]


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class FailuresOfTheIndependentCheck(unittest.TestCase):
    """The failures that the independent check of the previous round found (gazewake_qt/README.txt), each reproduced here before it was fixed:
    1 playing on after a pause seeks again and again, 2 a seek during play to a cached picture resumes at the old place, 3 a frame table with one row more than the
    video wedges the player, 4 `settled` of the old picture comes before the answer to a step made during play."""

    def driver(self, clip, **options):
        from gazewake_qt import qt_bench
        d = qt_bench.Driver(clip, **options)
        self.addCleanup(d.close)
        return d

    def laggy_qt(self, late: int = 3):
        """Qt that pauses `late` pictures late at the end of every run forward (measured at 1600 x 1200: Qt delivers several more pictures before the pause takes
        effect): deterministic, so the test does not depend on the speed of the PC. Two things are modelled, both of what Qt really does:
        1. The pictures that Qt delivers while the pause is late are on their way to the player (the converter is slower than the decoder at 16x): they are held back
           and reach the player together when the pause takes effect, so the player cannot see where Qt stopped before it has stopped, and it is not told that it is
           idle (`settled`) before the pause has taken effect. (The old player looked at Qt's place as soon as the run forward's own picture was back, found it
           there, and played on: with only the dropping below it passed this test in 10 of 10 runs. With the holding it sees Qt's place after the overshoot and
           seeks again and again.) This is also what removed the race of the first version of this test, in which `settled` came before the late pictures and the
           late pause then fired after the player's `play()`: it failed on the fixed player in 9 of 10 runs when it ran alone, and passed in a full-file run.
        2. A pause that Qt had already queued when the player moved on is dropped by Qt when a NEWER command arrives (play, seek, run forward): Qt never pauses after
           the player's newer command. Here that is: a late pause that has not taken effect yet is cancelled (and the held pictures go on their way) as soon as the
           player issues one of those commands. In this test no late pause is ever pending at such a moment because of 1 (measured: `_test_dropped` is 0 in 12 of 12 runs,
           and the fixed player passes 20 of 20 runs in each decoding mode with the dropping removed): it is kept because it is what Qt does, so that the model stays
           right for a test that issues a command while a pause is pending.
        `player._test_fired` counts the late pauses that took effect, `player._test_dropped` those that a newer command cancelled."""
        from gazewake_qt import qt_player
        player_class = qt_player.QtMultimediaPlayer
        original_frame = player_class._on_video_frame
        original_enqueue = player_class._enqueue

        def release(player):
            held, player._test_held = getattr(player, "_test_held", []), []
            for job in held:
                player._jobs.put(job)

        def end_nudge(player):
            player._op = None
            player._watchdog.stop()
            player._test_late = late

        def enqueue(player, job):
            if getattr(player, "_test_late", 0):                      # Qt's pause has not taken effect: this picture is on its way, the player counts it
                player._jobs_pending += 1
                player._test_held = getattr(player, "_test_held", []) + [job]
            else:
                original_enqueue(player, job)

        def frame(player, f):
            original_frame(player, f)
            left = getattr(player, "_test_late", 0)
            if left:
                player._test_late = left - 1
                if left == 1:
                    player._mp.pause()
                    player._mp.setPlaybackRate(player._speed)
                    player._test_fired = getattr(player, "_test_fired", 0) + 1
                    release(player)

        def drops_the_late_pause(original):
            def newer_command(player, *args, **kwargs):
                if getattr(player, "_test_late", 0):
                    player._test_late = 0
                    player._test_dropped = getattr(player, "_test_dropped", 0) + 1
                    release(player)
                return original(player, *args, **kwargs)
            return newer_command
        patches = [mock.patch.object(player_class, "_end_nudge", end_nudge), mock.patch.object(player_class, "_enqueue", enqueue),
                   mock.patch.object(player_class, "_on_video_frame", frame)]
        for name in ("_begin_steady", "_start_seek", "_start_nudge"):                                    # the three ways the player commands Qt to play or to move
            patches.append(mock.patch.object(player_class, name, drops_the_late_pause(getattr(player_class, name))))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    # ---- 1
    def test_playing_on_when_qt_is_ahead_of_the_shown_picture_starts_at_once_and_does_not_seek_again_and_again(self):
        never_drop_pictures(self)
        clip = clip_of("t_cfr")
        self.laggy_qt()
        d = self.driver(clip)
        d.run(d.pl.seekToFrame, 40)
        frames, _ms, settled = d.run(d.pl.step, -1)
        self.assertEqual([f[0] for f in frames], [39])
        self.assertGreater(d.pl.cursor, 39, "the test needs Qt to be ahead of the picture that is shown")
        self.assertGreaterEqual(getattr(d.pl, "_test_fired", 0), 1, "the injected late pause did not take effect")
        d.pl.cache.clear()
        d.frames.clear()
        seeks0 = d.pl.stats.seeks
        d.pl.play()
        started = d.wait(lambda: len(d.frames) >= 4, 8000)
        d.pl.pause()
        self.assertTrue(started, f"playing did not start within 8 s ({d.pl.stats.seeks - seeks0} seeks, errors {d.errors[-2:]})")
        self.assertEqual([f[0] for f in d.frames[:4]], [40, 41, 42, 43], "playing goes on with the picture after the shown one")
        self.assertLessEqual(d.pl.stats.seeks - seeks0, 2, "starting to play costs one seek here (a loop of them or the cap of 4 means the positioning window was lost)")
        self.assertEqual(d.pl.stats.position_failed, 0, "playing on was positioned exactly, not given up")
        self.assertEqual([problems(clip, [f], f[0]) for f in d.frames[:4]], [[]] * 4)

    def test_a_run_forward_for_a_request_is_told_to_stop_exactly_at_the_picture_that_was_asked_for(self):
        """The picture at which the player tells Qt to stop a run forward for a request is the wanted picture itself. A run forward that goes one picture too far
        (the player's `_target` for a request could say so) still shows the right picture, so no picture check sees it, and the tests that happen to feel it (a
        picture that Qt does not deliver at that place) do so on some PCs and not on others: the stop that is set is what is checked here, which is the same on every PC."""
        from gazewake_qt import qt_player
        clip = clip_of("t_cfr")
        started = []
        original = qt_player.QtMultimediaPlayer._start_nudge

        def start_nudge(player, g):
            original(player, g)
            started.append((g, player._nudge_hi, player._goal_emit))
        patch = mock.patch.object(qt_player.QtMultimediaPlayer, "_start_nudge", start_nudge)
        patch.start()
        self.addCleanup(patch.stop)
        d = self.driver(clip)
        for want in (40, 50, 62):                              # the first: a seek, then a run forward; the others are within the reach of a run forward from where Qt stands
            frames, _ms, settled = d.run(d.pl.seekToFrame, want)
            self.assertTrue(settled, want)
            self.assertEqual(problems(clip, frames, want), [], want)
        runs = [(g, stop) for g, stop, emit in started if emit]
        self.assertGreaterEqual(len(runs), 3, started)
        self.assertEqual([stop for g, stop in runs], [g for g, stop in runs], f"every run forward for a request stops at the picture asked for: {started}")

    # ---- 2
    def test_a_seek_during_play_to_a_picture_in_the_cache_goes_on_playing_from_that_picture(self):
        never_drop_pictures(self)
        clip = clip_of("t_cfr")
        d = self.driver(clip)
        d.run(d.pl.seekToFrame, 5)
        d.pl.setSpeed(2.0)
        d.frames.clear()
        d.pl.play()
        self.assertTrue(d.wait(lambda: len(d.frames) >= 30, 20000))
        target = d.frames[8][0]
        self.assertIn(target, d.pl.cache, "pictures that were played are in the cache")
        d.frames.clear()
        d.pl.seekToFrame(target)
        got = d.wait(lambda: len(d.frames) >= 11, 8000)
        d.pl.pause()
        labels = [f[0] for f in d.frames[:11]]
        self.assertTrue(got, f"only {labels} came after the seek")
        self.assertEqual(labels, list(range(target, target + 11)), "the picture from the cache, then playing on from it")
        self.assertEqual([problems(clip, [f], f[0]) for f in d.frames[:11]], [[]] * 11)

    def test_a_step_during_play_to_a_picture_in_the_cache_stays_there(self):
        clip = clip_of("t_cfr")
        d = self.driver(clip)
        d.run(d.pl.seekToFrame, 5)
        d.pl.setSpeed(2.0)
        d.frames.clear()
        d.pl.play()
        self.assertTrue(d.wait(lambda: len(d.frames) >= 20, 20000))
        before = d.pl.shown
        d.events.clear()
        d.frames.clear()
        d.pl.step(-3)
        self.assertTrue(d.wait(lambda: any(e[0] == "settled" for e in d.events), 8000))
        self.assertEqual(d.pl.shown, before - 3)
        self.assertFalse(d.pl.playing)
        d.wait(lambda: len(d.frames) > 1, 300)                           # (bounds a wait for something that must NOT happen)
        self.assertEqual([f[0] for f in d.frames], [before - 3], "one picture, and no playing on afterwards")

    # ---- 4
    def test_settled_comes_after_the_answer_to_a_step_made_during_play(self):
        clip = clip_of("t_cfr")
        d = self.driver(clip)
        d.run(d.pl.seekToFrame, 5)
        d.pl.setSpeed(2.0)
        d.frames.clear()
        d.pl.play()
        self.assertTrue(d.wait(lambda: len(d.frames) >= 12, 20000))
        before = d.pl.shown
        d.events.clear()
        d.pl.step(1)
        self.assertTrue(d.wait(lambda: any(e[0] == "settled" for e in d.events), 20000))
        first_settled = next(i for i, e in enumerate(d.events) if e[0] == "settled")
        self.assertEqual(d.events[first_settled], ("settled", before + 1), f"settled must carry the picture that answered the step: {d.events[:6]}")
        self.assertIn(("frame", before + 1), d.events[:first_settled], "the picture comes before settled")

    def test_settled_comes_after_the_answer_when_the_step_has_to_decode_the_picture(self):
        clip = clip_of("t_cfr")
        d = self.driver(clip)
        d.run(d.pl.seekToFrame, 5)
        d.pl.setSpeed(2.0)
        d.frames.clear()
        d.pl.play()
        self.assertTrue(d.wait(lambda: len(d.frames) >= 12, 20000))
        d.pl.cache.clear()
        before = d.pl.shown
        d.events.clear()
        d.pl.step(-2)
        self.assertTrue(d.wait(lambda: any(e[0] == "settled" for e in d.events), 20000))
        first_settled = next(i for i, e in enumerate(d.events) if e[0] == "settled")
        self.assertEqual(d.events[first_settled], ("settled", before - 2), d.events[:6])
        self.assertEqual(problems(clip, d.frames[-1:], before - 2), [])

    def test_a_picture_that_was_shown_before_is_passed_over_when_playing_on(self):
        """Playing on may start Qt a picture or two before the shown one; a picture of the old run that arrives late is passed over too, never shown again."""
        from PySide6.QtGui import QImage
        never_drop_pictures(self)
        clip = clip_of("t_cfr")
        d = self.driver(clip)
        d.run(d.pl.seekToFrame, 30)
        stop = d.pl.shown
        d.frames.clear()
        d.pl.play()
        late = QImage(8, 8, QImage.Format.Format_RGB32)
        d.pl._hop.emit(stop - 1, late, clip.table[stop - 1], clip.table[stop], False)
        d.pl._hop.emit(stop, late, clip.table[stop], clip.table[stop + 1], False)
        self.assertTrue(d.wait(lambda: len(d.frames) >= 4, 8000))
        d.pl.pause()
        self.assertEqual([f[0] for f in d.frames[:4]], [stop + 1, stop + 2, stop + 3, stop + 4])
        self.assertEqual(problems(clip, d.frames[:1], stop + 1), [])

    # ---- 3
    def test_a_frame_table_with_one_row_more_than_the_video_is_refused_with_both_numbers_and_every_request_is_answered(self):
        clip = clip_of("t_cfr")
        table = list(clip.table) + [clip.table[-1] + 33.3]
        d = self.driver(clip, table=table)
        self.assertTrue(d.pl.failed)
        self.assertFalse(d.pl.ready)
        self.assertTrue(d.wait(lambda: any("The frame table has 91 rows but the video has 90 pictures." in e for e in d.errors), 5000), d.errors)
        before = d.settled
        for want in (5, 90, 0):
            frames, _ms, settled = d.run(d.pl.seekToFrame, want)
            self.assertTrue(settled, f"the request for picture {want} was never answered")
            self.assertEqual([f[0] for f in frames], [])
            self.assertIn(want, d.unavailable)
        self.assertEqual(d.settled, before + 3)
        d.pl.close()

    def test_a_goal_that_can_never_be_reached_ends_with_an_error_and_the_player_goes_on(self):
        """The backstop that does not depend on the index of the video: with the up-front check out of action, the one row more is found out by trying, in a few seeks."""
        from gazewake_qt import mp4_info
        clip = clip_of("t_cfr")
        table = list(clip.table) + [clip.table[-1] + 33.3]
        with mock.patch.object(mp4_info, "read_info", side_effect=mp4_info.Mp4Error("test: no index")):
            d = self.driver(clip, table=table)
        self.assertTrue(d.wait(lambda: d.pl.ready, 20000))
        frames, _ms, settled = d.run(d.pl.seekToFrame, 90, timeout_ms=8000)
        self.assertTrue(settled, "a picture that does not exist must end with an answer, not with silence")
        self.assertEqual([f[0] for f in frames], [])
        self.assertEqual(d.unavailable, [90])
        self.assertTrue(any("could not be shown" in e for e in d.errors), d.errors)
        self.assertLessEqual(d.pl.stats.seeks, 8, "the goal is given up after a few planned seeks")
        frames, _ms, settled = d.run(d.pl.seekToFrame, 5, timeout_ms=8000)
        self.assertTrue(settled)
        self.assertEqual(problems(clip, frames, 5), [])
        self.assertEqual(d.finished, 0)

    def test_a_shorter_table_than_the_video_is_fine(self):
        clip = clip_of("t_cfr")
        d = self.driver(clip, table=list(clip.table[:80]))
        self.assertFalse(d.pl.failed)
        for want in (0, 79, 40, 10):
            frames, _ms, settled = d.run(d.pl.seekToFrame, want)
            self.assertTrue(settled)
            self.assertEqual(problems(clip, frames, want), [], want)


@unittest.skipUnless(HAVE_AV, "PyAV (clip maker and oracle) is needed")
class OpenGopClip(unittest.TestCase):
    """The recipe `open_gop_like` of gazewake_qt/qt_clips.py writes a REAL open GOP: key frames that are no IDR pictures, with pictures after them in the stream that are
    shown before them (leading pictures). The first round believed x264 could not do that, so it tested the detection on hand-assembled indexes only (kept, in
    tests/test_mp4_info.py). The clip is judged here by PyAV's packets and pictures, not by the reader under test."""

    N = 120

    @classmethod
    def setUpClass(cls):
        from gazewake_qt import qt_clips
        cls.tmp = tempfile.TemporaryDirectory(prefix="gw_opengop_")
        cls.made = qt_clips.make_recipe(Path(cls.tmp.name), "open_gop_like", n=cls.N)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_packets_say_that_pictures_follow_a_key_frame_and_are_shown_before_it_and_the_reader_agrees(self):
        import av
        from gazewake_qt import mp4_info
        with av.open(self.made["mp4"]) as c:
            packets = [p for p in c.demux(c.streams.video[0]) if p.size]
        leading, last_key = 0, None
        for p in packets:
            if p.is_keyframe:
                last_key = p.pts
            elif last_key is not None and p.pts < last_key:
                leading += 1
        self.assertEqual(len(packets), self.N)
        self.assertGreater(leading, 0, "the clip has no leading pictures: the recipe does not write an open GOP")
        with open(self.made["mp4"], "rb") as f:
            info = mp4_info.read_info(f)
        self.assertEqual((info.reordered, info.leading_pictures, info.picture_count), (True, leading, self.N))
        self.assertEqual((info.width, info.height, info.profile), (640, 480, "High"))

    def test_pyav_decodes_every_picture_in_order_with_its_own_number(self):
        import av
        from gazewake_qt import makeclip
        numbers, times = [], []
        with av.open(self.made["mp4"]) as c:
            stream = c.streams.video[0]
            for frame in c.decode(stream):
                rgb = frame.reformat(format="rgb24")
                plane = rgb.planes[0]
                numbers.append(makeclip.picture_number(memoryview(plane), plane.line_size, rgb.width))
                times.append(frame.pts)
        self.assertEqual(numbers, list(range(self.N)), "a leading picture was decoded wrongly or shown at the wrong place")
        self.assertTrue(all(b > a for a, b in zip(times, times[1:])))


def run_python(script_or_args, *args, timeout=300, env_extra=None):
    """Run a child Python (isolated, UTF-8) and return the finished process; a hang is a failure after `timeout` seconds."""
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", **(env_extra or {})}
    return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", *script_or_args, *args], capture_output=True, text=True, timeout=timeout, env=env)


POLICY_SCRIPT = r"""
import json, os, random, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[1] + "/tests")
from pathlib import Path
from unittest import mock
from gazewake_qt import appearance, mp4_info, qt_bench, qt_player
appearance.prepare_offscreen()
appearance.make_app()
folder, case = Path(sys.argv[2]), sys.argv[3]
out = {"case": case}


def open_driver(name, **options):
    clip = qt_bench.Clip(folder, name)
    clip.build_oracle(random.Random(1), full=2)
    return qt_bench.Driver(clip, **options)


def content(d, want):
    frames, _ms, _ok = d.run(d.pl.seekToFrame, want, timeout_ms=10000)
    if not frames:
        return {"unavailable": list(d.unavailable)}
    c = qt_bench.check_picture(d.clip, frames[0][1], want)
    return {"label": frames[0][0], "mad": round(c["mad"], 2), "number_ok": c["number_ok"]}


def facts(d):
    info = d.pl.info
    return {"decoding": d.pl.decoding, "process": qt_player.process_decoding(), "pixel_format": d.pl.pixel_format, "warnings": d.warnings, "errors": d.errors,
            "failed": d.pl.failed, "range": None if info is None else info.color_range, "codec": None if info is None else info.codec,
            "reordered": None if info is None else info.reordered, "leading": None if info is None else info.leading_pictures}


def every_picture(d):
    # Every picture of the clip, each asked for once in a shuffled order (and the first and the last once more), judged as the other tests judge a picture: the
    # label, the number written in it, the nearest oracle frame and the pixel difference. Counts only.
    order = list(range(d.clip.n))
    random.Random(3).shuffle(order)
    order += [0, d.clip.n - 1]
    wrong, unavailable = [], []
    for want in order:
        frames, _ms, _ok = d.run(d.pl.seekToFrame, want, timeout_ms=10000)
        if not frames:
            unavailable.append(want)
            continue
        c = qt_bench.check_picture(d.clip, frames[0][1], want)
        if frames[0][0] != want or not c["number_ok"] or not c["nearest_ok"] or c["mad"] > 3.0:
            wrong.append((want, frames[0][0], c["number"], round(c["mad"], 1)))
    return {"asked": len(order), "wrong": len(wrong), "wrong_examples": wrong[:6], "unavailable": len(unavailable), "unavailable_examples": unavailable[:6]}


def with_info(**changes):
    real = mp4_info.read_info

    def patched(f):
        info = real(f)
        for k, v in changes.items():
            setattr(info, k, v)
        return info
    return mock.patch.object(mp4_info, "read_info", patched)


if case == "full_range_first":
    d = open_driver("fullrange")
    out.update(facts(d), results=[content(d, w) for w in (0, 17, 40)])
elif case == "full_range_asked_for_hardware":
    d = open_driver("fullrange", hardware_decoding=True)
    out.update(facts(d), results=[content(d, w) for w in (0, 17, 40)])
elif case == "full_range_after_hardware":
    d1 = open_driver("limited")
    out["first"] = facts(d1)
    d1.close()
    d = open_driver("fullrange")
    out.update(facts(d), results=[content(d, w) for w in (0, 17, 40)])
elif case == "leading_pictures_after_hardware":
    d1 = open_driver("limited")
    out["first"] = facts(d1)
    d1.close()
    with with_info(reordered=True, leading_pictures=3):
        d = open_driver("limited")
    out.update(facts(d))
    d.wait(lambda: d.pl.failed, 5000)
    out.update(facts(d))
    out["results"] = [content(d, w) for w in (5, 30)]
    out["settled"] = d.settled
elif case == "leading_pictures_first":
    with with_info(reordered=True, leading_pictures=3):
        d = open_driver("limited")
    out.update(facts(d), results=[content(d, w) for w in (0, 17, 40)])
elif case == "unreadable_index_first":
    with mock.patch.object(mp4_info, "read_info", side_effect=mp4_info.Mp4Error("test: the index is broken")):
        d = open_driver("limited")
    out.update(facts(d), results=[content(d, w) for w in (0, 17, 40)])
elif case in ("open_gop_first", "hevc_first"):                  # a real clip (x264 with an open GOP, libx265), no patched index
    d = open_driver("opengop" if case == "open_gop_first" else "hevc")
    out.update(facts(d), every=every_picture(d) if d.pl.ready else {"not_ready": True})        # (a Qt that cannot open the video: the test says so and is skipped)
elif case == "open_gop_after_hardware":
    d1 = open_driver("limited")
    out["first"] = facts(d1)
    d1.close()
    d = open_driver("opengop")
    d.wait(lambda: d.pl.failed, 5000)
    out.update(facts(d))
    out["results"] = [content(d, w) for w in (5, 30)]
    out["settled"] = d.settled
d.close()
print("RESULT " + json.dumps(out))
"""


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class DecodingPolicy(unittest.TestCase):
    """What the player does with what the video's own index says (gazewake_qt/mp4_info.py). Qt chooses hardware or software decoding once per process, so each case
    runs in a child process of its own."""

    @classmethod
    def setUpClass(cls):
        from gazewake_qt import qt_clips
        qt_clips.make_recipe(STATE["folder"], "full_range_like", n=60, width=320, height=240, file_name="fullrange")
        qt_clips.make_recipe(STATE["folder"], "cloud_like", n=60, width=320, height=240, file_name="limited")
        qt_clips.make_recipe(STATE["folder"], "open_gop_like", n=120, file_name="opengop")                 # a real open GOP (640 x 480), see OpenGopClip
        if qt_clips.find_hevc_encoder():
            qt_clips.make_recipe(STATE["folder"], "hevc_like", n=60, file_name="hevc")

    def case(self, name, env_extra=None):
        done = run_python(["-c", POLICY_SCRIPT, str(ROOT), str(STATE["folder"]), name], timeout=240, env_extra=env_extra)
        lines = [ln for ln in done.stdout.splitlines() if ln.startswith("RESULT ")]
        self.assertEqual(done.returncode, 0, done.stdout[-800:] + done.stderr[-1500:])
        self.assertTrue(lines, done.stdout[-800:])
        import json
        return json.loads(lines[-1][7:])

    def test_a_full_range_video_gets_software_decoding_when_it_comes_first_and_its_colours_are_right(self):
        r = self.case("full_range_first")
        self.assertEqual(r["range"], "full")
        self.assertEqual((r["decoding"], r["process"], r["pixel_format"]), ("software", "software", "Format_YUV420P"), r)
        self.assertEqual(r["warnings"], [], "nothing to warn about: the colours are right")
        for res in r["results"]:
            self.assertTrue(res["number_ok"] and res["mad"] <= 3.0, r["results"])

    def test_a_full_range_video_that_is_asked_for_hardware_decoding_is_shown_with_a_warning_about_colours(self):
        r = self.case("full_range_asked_for_hardware")
        if r["decoding"] != "hardware":
            self.skipTest("this PC does not decode this video on the graphics card, so there is nothing to warn about")
        self.assertTrue(any("colours" in w and "not exact" in w for w in r["warnings"]), r["warnings"])
        self.assertFalse(r["failed"])
        for res in r["results"]:
            self.assertTrue(res["number_ok"], r["results"])                    # the picture is the right one; only its colours are off
        self.assertGreater(max(res["mad"] for res in r["results"]), 3.0, "the colour error of hardware decoding of full-range video is what the warning is about")

    def test_a_full_range_video_after_hardware_decoding_has_started_is_shown_with_a_warning(self):
        r = self.case("full_range_after_hardware")
        if r["first"]["decoding"] != "hardware":
            self.skipTest("this PC does not decode on the graphics card")
        self.assertEqual(r["process"], "hardware")
        self.assertEqual(r["decoding"], "hardware")
        self.assertTrue(any("colours" in w and "not exact" in w and "Open this video first" in w for w in r["warnings"]), r["warnings"])
        self.assertFalse(r["failed"])
        self.assertTrue(all(res["number_ok"] for res in r["results"]), r["results"])

    def test_leading_pictures_of_an_open_gop_are_refused_when_the_graphics_card_has_already_been_chosen(self):
        """(The index is patched, on an ordinary clip; the same with a real open GOP clip follows.) Hardware decoding can show a WRONG picture there: never shown."""
        r = self.case("leading_pictures_after_hardware")
        if r["first"]["decoding"] != "hardware":
            self.skipTest("this PC does not decode on the graphics card")
        self.assertTrue(r["failed"], r)
        self.assertTrue(any("graphics card" in e and "open GOP" in e for e in r["errors"]), r["errors"])
        self.assertTrue(all("unavailable" in res for res in r["results"]), r["results"])
        self.assertEqual(r["settled"], 2, "every request is answered")

    def test_leading_pictures_of_an_open_gop_get_software_decoding_when_the_video_comes_first(self):
        r = self.case("leading_pictures_first")
        self.assertEqual((r["decoding"], r["process"], r["failed"]), ("software", "software", False), r)
        self.assertTrue(any("B-frames" in w for w in r["warnings"]), r["warnings"])
        self.assertTrue(all(res["number_ok"] and res["mad"] <= 3.0 for res in r["results"]), r["results"])

    def test_a_real_open_gop_clip_gets_software_decoding_when_it_comes_first_and_every_picture_is_right(self):
        """The clip is the recipe `open_gop_like` (x264, B-frames, open GOP: key frames with leading pictures), not a patched index. Opened first in the process, the
        player reads the leading pictures from the index and chooses software decoding itself; with software decoding forced for the process it is the same decoding.
        Every picture is asked for once (shuffled) and judged by the number written in it, the nearest oracle picture and the pixels."""
        for label, extra in (("default", None), ("software forced", {"QT_FFMPEG_DECODING_HW_DEVICE_TYPES": "none"})):
            with self.subTest(label):
                r = self.case("open_gop_first", extra)
                self.assertEqual((r["codec"], r["reordered"]), ("h264", True), r)
                self.assertGreater(r["leading"], 0, "the reader must find the leading pictures of this clip")
                self.assertEqual((r["decoding"], r["process"], r["failed"], r["pixel_format"]), ("software", "software", False, "Format_YUV420P"), r)
                self.assertTrue(any("B-frames" in w for w in r["warnings"]), r["warnings"])
                self.assertEqual(r["errors"], [])
                every = r["every"]
                self.assertEqual(every["asked"], 122)
                self.assertEqual((every["wrong"], every["unavailable"]), (0, 0), every)

    def test_a_real_open_gop_clip_is_refused_when_the_graphics_card_has_already_been_chosen(self):
        r = self.case("open_gop_after_hardware")
        if r["first"]["decoding"] != "hardware":
            self.skipTest("this PC does not decode on the graphics card")
        self.assertGreater(r["leading"], 0)
        self.assertTrue(r["failed"], r)
        self.assertTrue(any("graphics card" in e and "open GOP" in e for e in r["errors"]), r["errors"])
        self.assertTrue(all("unavailable" in res for res in r["results"]), r["results"])
        self.assertEqual(r["settled"], 2, "every request is answered")

    def test_an_h265_clip_has_an_unknown_colour_range_so_it_gets_software_decoding_and_every_picture_is_right(self):
        """The reader does not parse the H.265 sequence parameter set (no colour range), so every H.265 video is decoded by software: the cost of not parsing it."""
        from gazewake_qt import qt_clips
        if qt_clips.find_hevc_encoder() is None:
            self.skipTest("this PyAV has no H.265 encoder that works (libx265): there is no clip to test with")
        r = self.case("hevc_first")
        every = r["every"]
        if every.get("not_ready"):                                    # (decide first: a Qt that cannot open H.265 never gets as far as the decoding choice)
            self.skipTest("this Qt cannot open an H.265 video here, so there is no picture to judge")
        self.assertEqual((r["codec"], r["range"]), ("hevc", "unknown"), r)
        self.assertEqual((r["decoding"], r["process"], r["failed"]), ("software", "software", False), r)
        self.assertTrue(any("H.265" in w and "colour range" in w for w in r["warnings"]), r["warnings"])
        self.assertEqual(every["asked"], 62)
        self.assertEqual((every["wrong"], every["unavailable"]), (0, 0), every)

    def test_an_index_that_cannot_be_read_is_a_warning_with_the_reason_and_software_decoding(self):
        r = self.case("unreadable_index_first")
        self.assertEqual((r["decoding"], r["failed"], r["range"]), ("software", False, None), r)
        self.assertTrue(any("test: the index is broken" in w for w in r["warnings"]), r["warnings"])
        self.assertTrue(all(res["number_ok"] and res["mad"] <= 3.0 for res in r["results"]), r["results"])


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class WarningsAndUnavailablePictures(unittest.TestCase):
    def driver(self, name, **options):
        from gazewake_qt import qt_bench
        d = qt_bench.Driver(clip_of(name), **options)
        self.addCleanup(d.close)
        return d

    def test_a_video_with_b_frames_warns_once_and_says_what_happens_to_pictures_qt_does_not_deliver(self):
        d = self.driver("t_vfr")
        self.assertTrue(d.pl.info.reordered)
        self.assertEqual(len([w for w in d.warnings if "B-frames" in w]), 1, d.warnings)
        self.assertIn("unavailable", d.warnings[0])
        self.assertEqual(d.pl.warnings, d.warnings, "the property holds what the signal sent")

    def test_a_video_without_b_frames_has_no_warning(self):
        d = self.driver("t_cfr")
        self.assertEqual((d.warnings, d.pl.info.reordered, d.pl.info.picture_count), ([], False, 90))

    def test_a_picture_that_qt_never_delivers_is_reported_unavailable_quickly_and_the_picture_before_it_stays(self):
        from gazewake_qt import qt_player
        clip = clip_of("t_cfr")
        original = qt_player.QtMultimediaPlayer._on_video_frame

        def frame(player, f):
            if f.isValid() and f.startTime() >= 0 and qt_player.match_start(player._table.t, f.startTime() / 1000.0 - player._off_ms, player._tol_ms) == 50:
                return                                                         # Qt never delivers picture 50 (at any speed): what the README describes for VFR clips with B-frames
            original(player, f)
        with mock.patch.object(qt_player.QtMultimediaPlayer, "_on_video_frame", frame):
            d = self.driver("t_cfr")
            frames, _ms, settled = d.run(d.pl.seekToFrame, 30)
            self.assertEqual(problems(clip, frames, 30), [])
            frames, _ms, settled = d.run(d.pl.seekToFrame, 50, timeout_ms=8000)
            self.assertTrue(settled, "a picture that never comes must end with an answer within seconds")
            self.assertEqual([f[0] for f in frames], [], "nothing is shown in its place")
            self.assertEqual(d.unavailable, [50])
            self.assertEqual(d.pl.shown, 30, "the picture before it stays")
            self.assertTrue(any("could not be shown" in e for e in d.errors), d.errors)
            self.assertLessEqual(d.pl.stats.seeks, 8)
            for want in (51, 49, 10):
                frames, _ms, settled = d.run(d.pl.seekToFrame, want, timeout_ms=8000)
                self.assertTrue(settled)
                self.assertEqual(problems(clip, frames, want), [], want)
            frames, _ms, settled = d.run(d.pl.step, 1, timeout_ms=8000)                  # stepping on from 10 works, stepping onto 50 is reported again
            d.run(d.pl.seekToFrame, 49, timeout_ms=8000)
            frames, _ms, settled = d.run(d.pl.step, 1, timeout_ms=8000)
            self.assertTrue(settled)
            self.assertEqual(d.unavailable, [50, 50])


GATE_STREAM_NAMES = ("neon_1600", "neon_cb_1600", "cloud_1600")


def read_gate(out_dir, decode, name):
    import json
    return json.loads((Path(out_dir) / f"qt_{decode}_gate_{name}.json").read_text(encoding="utf-8"))


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class AccuracyGate(unittest.TestCase):
    """The accuracy gate of gazewake_qt/qt_bench.py (quick mode), on made-up clips that look like what the cameras write (qt_clips.py: neon_like 1600 x 1200 Baseline,
    its constrained twin that the graphics card decodes, cloud_like): seeks, steps and playing, every picture judged by the number written in it. Hardware and software
    decoding are fixed once per process, so each runs in a child process; each child runs the gate with the default cache and with none."""

    @classmethod
    def setUpClass(cls):
        from gazewake_qt import qt_bench
        cls.out = Path(tempfile.mkdtemp(prefix="gw_gate_out_", dir=STATE["folder"]))
        for name in GATE_STREAM_NAMES:
            qt_bench.make_clip_files(STATE["folder"], name)

    def gate(self, decode):
        done = run_python([str(ROOT / "gazewake_qt" / "qt_bench.py"), "run", "--dir", str(STATE["folder"]), "--out-dir", str(self.out), "--decode", decode, "--sections", "gate",
                           "--streams", *GATE_STREAM_NAMES], timeout=900)
        self.assertIn(done.returncode, (0, 1), done.stdout[-600:] + done.stderr[-1500:])
        results = {name: read_gate(self.out, decode, name) for name in GATE_STREAM_NAMES}
        for name, r in results.items():
            self.assertEqual(done.returncode == 0, all(x["bad"] == 0 for x in results.values()))
            self.assertFalse(r["aborted"], (name, r["runs"]))
            self.assertEqual(r["bad"], 0, (name, [run["failures"] for run in r["runs"].values()], [run["errors"] for run in r["runs"].values()]))
            self.assertGreaterEqual(r["checked"], 300, name)
            self.assertEqual(r["counts"].get("ok", 0), r["checked"], f"{name}: every picture of a made-up clip can be told by its number")
            self.assertGreaterEqual(r["sequence_checked"], 8, name)
            self.assertEqual(r["sequence_counts"].get("ok", 0) + r["sequence_counts"].get("dropped", 0), r["sequence_checked"],
                             f"{name}: pictures must go on from the right place while playing (a few dropped because the GUI thread was behind are `dropped`, not wrong)")
        return results

    def test_software_decoding(self):
        results = self.gate("sw")
        for name, r in results.items():
            for run in r["runs"].values():
                self.assertEqual((run["decoding"], run["pixel_format"]), ("software", "Format_YUV420P"), name)

    def test_default_decoding(self):
        """The default is the graphics card where the PC offers it. (The camera's own non-constrained Baseline is decoded by software even then: the stream
        neon_1600 says so in its `decoding`, and that is a result, not a failure.)"""
        results = self.gate("default")
        seen = {name: sorted({run["decoding"] for run in r["runs"].values()}) for name, r in results.items()}
        for name in GATE_STREAM_NAMES:
            self.assertIn(seen[name], (["software"], ["hardware"]), seen)          # (on the PC of the builder: neon_1600 software, neon_cb_1600 and cloud_1600 hardware)


SAMPLE_STREAMS = ("simple", "audiovisual", "PLR", "simple1", "simple2")


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class PublicSampleGate(unittest.TestCase):
    """The same gate on the camera streams of the public sample recordings (read only, re-packed into a scratch zip with the video stored; never copied into the
    repository). They have no number in the picture: each picture is compared with a sequential PyAV decode of the same stream, and its ordinal is only counted as
    verified where the oracle's own neighbouring pictures differ (nearly static scenes cannot be told apart by their content: those are counted as `ambiguous`)."""

    @classmethod
    def setUpClass(cls):
        from gazewake_qt import qt_clips
        if qt_clips.sample_dir() is None or any(qt_clips.find_sample(k) is None for k in SAMPLE_STREAMS):
            raise unittest.SkipTest("the public sample recordings are not here (set GAZEWAKE_SAMPLE_ZIP_DIR)")
        cls.out = Path(tempfile.mkdtemp(prefix="gw_sample_out_", dir=STATE["folder"]))

    def gate(self, decode):
        done = run_python([str(ROOT / "gazewake_qt" / "qt_bench.py"), "run", "--dir", str(STATE["folder"]), "--out-dir", str(self.out), "--decode", decode, "--sections", "gate",
                           "--streams", *[f"sample:{k}" for k in SAMPLE_STREAMS]], timeout=1500)
        self.assertIn(done.returncode, (0, 1), done.stdout[-600:] + done.stderr[-1500:])
        results = {k: read_gate(self.out, decode, f"sample_{k}") for k in SAMPLE_STREAMS}
        for key, r in results.items():
            self.assertFalse(r["aborted"], (key, r["runs"]))
            self.assertEqual(r["bad"], 0, (key, [run["failures"] for run in r["runs"].values()], [run["errors"] for run in r["runs"].values()]))
            self.assertGreaterEqual(r["checked"], 300, key)
            self.assertGreaterEqual(r["counts"].get("ok", 0), 3 if key == "PLR" else 150, (key, r["counts"]))
            self.assertEqual(r["counts"].get("ok", 0) + r["counts"].get("ambiguous", 0), r["checked"], key)
            self.assertEqual(r["sequence_counts"].get("ok", 0) + r["sequence_counts"].get("dropped", 0), r["sequence_checked"], key)
        return results

    def test_software_decoding(self):
        for key, r in self.gate("sw").items():
            for run in r["runs"].values():
                self.assertEqual(run["decoding"], "software", key)

    def test_default_decoding(self):
        self.gate("default")


@unittest.skipUnless(HAVE_QT and HAVE_AV, "PySide6 with QtMultimedia and PyAV (clip maker and oracle) are needed")
class GateChecksCanFail(unittest.TestCase):
    """Mutation proof of the content check: a player that gives the RIGHT label to the WRONG picture must fail the gate within seconds (the labels alone look fine)."""

    def run_gate(self, name="t_cfr", max_bad=1):
        from gazewake_qt import qt_bench
        import time
        t0 = time.perf_counter()
        r = qt_bench.gate_run(clip_of(name), True, max_bad=max_bad)
        return r, time.perf_counter() - t0

    def test_the_sequence_verdict_tells_dropped_pictures_from_playing_on_at_another_place(self):
        from gazewake_qt import qt_bench
        verdict = qt_bench.playing_verdict
        self.assertEqual(verdict([17, 18, 19, 20, 21, 22, 23, 24], 17, 2), "ok")
        self.assertEqual(verdict([17, 18, 20, 21, 22, 23, 24, 25], 17, 2), "ok", "a picture or two dropped is fine")
        self.assertEqual(verdict([17, 18, 19, 20, 25, 26, 27, 28], 17, 2), "dropped", "more were dropped: counted, not a failure")
        self.assertEqual(verdict([17, 40, 41, 42, 43, 44, 45, 46], 17, 2), "wrong_label", "playing on at the old place is a failure")
        self.assertEqual(verdict([17, 18, 18, 19], 17, 2), "wrong_label", "a picture shown twice")
        self.assertEqual(verdict([17, 19, 18, 20], 17, 2), "wrong_label", "out of order")
        self.assertEqual(verdict([18, 19, 20], 17, 2), "wrong_label", "the first picture must be the one asked for")
        self.assertEqual(verdict([18, 19, 20], 17, 2, max_first_gap=8), "ok")
        self.assertEqual(verdict([], 17, 2), "wrong_label")

    def test_an_unbroken_player_passes_the_gate_on_a_small_clip(self):
        r, seconds = self.run_gate(max_bad=3)
        self.assertEqual((r["bad"], r["aborted"]), (0, False), r["failures"])
        self.assertGreaterEqual(r["checked"], 120)

    def test_pictures_cached_under_the_next_number_are_caught_by_their_content_not_their_label(self):
        from gazewake_qt import qt_player
        real_keep = qt_player.QtMultimediaPlayer._keep

        def keep(player, idx, image):                                         # the cache hands out picture idx - 1 under the number idx
            real_keep(player, idx + 1, image)
        with mock.patch.object(qt_player.QtMultimediaPlayer, "_keep", keep):
            r, seconds = self.run_gate()
        self.assertTrue(r["aborted"] and r["bad"] >= 1, r)
        verdicts = {f["verdict"] for f in r["failures"]}
        self.assertTrue(verdicts & {"wrong_content", "wrong_label", "timeout", "wrong_count"}, r["failures"])
        self.assertLess(seconds, 60, "a broken player must fail within seconds")

    def test_an_emitted_picture_that_is_the_one_before_is_caught_by_the_number_in_it(self):
        from gazewake_qt import qt_player
        real_emit = qt_player.QtMultimediaPlayer._emit

        def emit(player, idx, image):
            earlier = player._cache.get(idx - 1)
            real_emit(player, idx, earlier if earlier is not None else image)
        with mock.patch.object(qt_player.QtMultimediaPlayer, "_emit", emit):
            r, seconds = self.run_gate()
        self.assertTrue(r["aborted"] and r["bad"] >= 1, r)
        self.assertIn("wrong_content", {f["verdict"] for f in r["failures"]}, r["failures"])
        self.assertLess(seconds, 60)

    def test_a_label_that_is_one_off_is_caught_within_seconds(self):
        from gazewake_qt import qt_player
        original = qt_player.match_start

        def broken(times, start_ms, tol):
            i = original(times, start_ms, tol)
            return None if i is None else min(i + 1, len(times) - 1)
        with mock.patch.object(qt_player, "match_start", broken):
            r, seconds = self.run_gate()
        self.assertTrue(r["aborted"] and r["bad"] >= 1, r)
        self.assertLess(seconds, 90, "a broken player must fail within seconds, not hang")

    def test_the_content_check_of_a_public_sample_catches_a_wrong_picture_under_the_right_label(self):
        from gazewake_qt import qt_bench, qt_clips, qt_player
        found = qt_clips.find_sample("simple")
        if found is None:
            self.skipTest("the public sample recordings are not here (set GAZEWAKE_SAMPLE_ZIP_DIR)")
        clip = qt_bench.SampleClip(qt_clips.sample_stream(found, STATE["folder"], "simple"))
        clip.build_oracle(random.Random(1))
        real_keep = qt_player.QtMultimediaPlayer._keep

        def keep(player, idx, image):
            real_keep(player, idx + 1, image)
        with mock.patch.object(qt_player.QtMultimediaPlayer, "_keep", keep):
            r = qt_bench.gate_run(clip, True, max_bad=1)
        self.assertTrue(r["aborted"] and r["bad"] >= 1, r)
        self.assertIn("wrong_content", {f["verdict"] for f in r["failures"]}, r["failures"])


if __name__ == "__main__":
    unittest.main()
