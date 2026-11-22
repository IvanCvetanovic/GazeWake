"""Tests of the Qt Multimedia player (gazewake_qt/qt_player.py and qt_device.py): is it frame exact without PyAV at run time?

Everything here is made up: small clips that PyAV encodes in a throw-away folder (PyAV is the clip maker and the oracle ONLY; the player under test does not use it),
inside made-up export zips from tests/synthetic.py. Each delivered picture is checked three ways against the sequential-decode oracle: the number written in the
picture, the nearest oracle frame, and the size of the pixel difference (Qt converts YUV to RGB by its own path, so a byte-for-byte hash is NOT expected to match).

Which tests run depends on what is installed, so the normal standard-library suite stays green:
  * the matching rule needs PySide6 (the module imports QtMultimedia) but no video: skipped without PySide6;
  * everything else needs PySide6 with QtMultimedia, PyAV (clip maker and oracle) and a working FFmpeg backend: skipped without them.
No test sleeps or checks a wall-clock threshold: they wait on signals and conditions with a timeout that only bounds a failure.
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
    "t_late": dict(w=160, h=120, n=90, gop=30, b=2, seed=19, noise=10, first_pts_ms=1000.0),      # the video track starts at 1 s; the frame table starts at 0
}


def qt_app():
    from gazewake_qt import appearance
    appearance.prepare_offscreen()
    return appearance.make_app()


def setUpModule():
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


if __name__ == "__main__":
    unittest.main()
