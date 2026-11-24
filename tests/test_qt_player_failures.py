"""Tests of what the Qt Multimedia player (gazewake_qt/qt_player.py) does with a video that Qt cannot open or cannot read to the end: every request must be ANSWERED
(a picture, or `unavailable`, then `settled`), nothing may raise into the caller, and close() must return.

Before this file a video that Qt could not open (junk bytes, an empty member, no index, a codec that Qt's FFmpeg refuses) left `failed` False and every request
unanswered: Qt reported `errorOccurred` and the status InvalidMedia and the player did nothing with it; only a 15 second "did not start" message told, and requests
stayed open for ever. A zip that was removed after the recording was loaded made the constructor raise; a zip that was CUT after it was loaded made close() hang for ever
(Qt's demux thread called the device's read in a tight loop at the end of the file: the child process test below).

Everything is made up: a small clip that PyAV encodes in a throw-away folder (PyAV is the clip maker only), put into made-up export zips from tests/synthetic.py. The tests
run on the offscreen platform, in this process, and wait on signals with a timeout that only bounds a failure (12 seconds; the constants OPEN_TIMEOUT_MS and WATCHDOG_MS of
the player are made small so that a broken player fails within seconds). Which cases Qt reports by itself (error + InvalidMedia: junk, empty, no index; the codec it refuses)
and which rely on the open timeout (measured: the first 200 bytes of a clip, an index that stops in the middle, Qt says nothing at all and the open timeout answers; and a
video that never answers, simulated by a player that ignores setSourceDevice) is stated in each test.
Later additions (the decoder leftovers round, gazewake_qt/README.txt "Videos that are cut short, the open timeout, Qt's own verdict and sound"):
  * QtAnswersAlone and its classes: the open timeout is 60 s, so only what Qt itself says can refuse a video (inputs: junk, a valid index over a payload of zeros or noise, a
    sample entry that no decoder fits; two simulated routes: only the status InvalidMedia, only an error);
  * CutShortVideos (and CutShortInSoftware, which runs in a child process that decodes by software, started by CutShortVideosBySoftware): files cut at 30, 60 and 90 % of their
    length, no patched time limits, every picture judged by its content, every lost picture answered at once;
  * OpenTimeoutDefaults, OpenTimeoutPolicy (a clock that the test advances), OpenTimeoutPolicyWithARealSlowDisk: the open is refused when nothing was read for the idle time, or at
    the cap, and not otherwise.
Needs PySide6 with QtMultimedia and PyAV; skipped without them (the default Python of the repository suites has neither).
Run:   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_qt_player_failures.py
"""
import io
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mock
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

WAIT_S = 12.0
STATE: dict = {}
N_FRAMES = 90


def setUpModule():
    if not (HAVE_AV and HAVE_QT):
        return
    import qt_long_helpers
    from gazewake_qt import appearance
    appearance.prepare_offscreen()
    STATE["app"] = appearance.make_app()
    if os.environ.get("GAZEWAKE_QT_SOFTWARE"):                                    # (the child process of CutShortVideosBySoftware: Qt chooses once per process, before the first player)
        from gazewake_qt import qt_player
        qt_player.configure_decoding(False)
    tmp = tempfile.TemporaryDirectory(prefix="gw_qtfail_")
    STATE["tmp"] = tmp
    folder = Path(tmp.name)
    STATE["folder"] = folder
    clip = folder / "good.mp4"
    made = qt_long_helpers.neon_like_clip(clip, N_FRAMES, size=(160, 120))
    STATE["pts"] = made["pts_ms"]
    STATE["good"] = clip.read_bytes()


def tearDownModule():
    if "tmp" in STATE:
        STATE["tmp"].cleanup()


def top_level_boxes(data: bytes) -> list[str]:
    """The names of the top-level boxes of an MP4 file, in file order."""
    names, pos = [], 0
    while pos + 8 <= len(data):
        size = int.from_bytes(data[pos:pos + 4], "big")
        names.append(data[pos + 4:pos + 8].decode("latin1"))
        if size == 1:
            size = int.from_bytes(data[pos + 8:pos + 16], "big")
        if size < 8:
            break
        pos += size
    return names


def moov_last(data: bytes) -> bytes:
    """The same video remuxed by PyAV without 'faststart': the index (moov) comes after the pictures (mdat)."""
    src, dst = STATE["folder"] / "moov_first.mp4", STATE["folder"] / "moov_last.mp4"
    src.write_bytes(data)
    with av.open(str(src)) as i, av.open(str(dst), "w", format="mp4") as o:
        s = o.add_stream_from_template(i.streams.video[0])
        for pkt in i.demux(i.streams.video[0]):
            if pkt.dts is None:
                continue
            pkt.stream = s
            o.mux(pkt)
    return dst.read_bytes()


def raw_video_in_mov(n: int) -> bytes:
    """Uncompressed video ('raw ' codec in a QuickTime file): Qt's FFmpeg backend cannot make a decoder for it ('Cannot create codec')."""
    path = STATE["folder"] / "raw.mov"
    with av.open(str(path), "w", format="mov") as o:
        s = o.add_stream("rawvideo", rate=30)
        s.width, s.height, s.pix_fmt = 160, 120, "yuv420p"
        for i in range(n):
            rgb = av.VideoFrame(160, 120, "rgb24")
            plane = rgb.planes[0]
            plane.update(bytes((x * 7 + i * 5) % 256 for x in range(plane.buffer_size)))
            fr = rgb.reformat(format="yuv420p")
            fr.pts, fr.time_base = i, s.time_base
            for pkt in s.encode(fr):
                o.mux(pkt)
        for pkt in s.encode(None):
            o.mux(pkt)
    return path.read_bytes()


def make_export(name: str, video: bytes) -> str:
    import synthetic
    path = STATE["folder"] / f"{name}.zip"
    synthetic.build_export_zip(path, video_bytes=video, frame_times_ms=STATE["pts"], deflate=False)
    return str(path)


class Run:
    """A player on a made-up export and everything it said, in order: ("frame", i), ("unavailable", i), ("settled", i), ("error", text), ("warning", text), ("playing", bool)."""

    def __init__(self, zip_path: str, **options):
        from gazewake_qt import data, qt_player
        self.rec = data.load(zip_path)
        self.events: list = []
        self.player = qt_player.QtMultimediaPlayer.from_recording(self.rec, **options)
        p, ev = self.player, self.events
        p.frameReady.connect(lambda i, img, ms: ev.append(("frame", i)))
        p.unavailable.connect(lambda i: ev.append(("unavailable", i)))
        p.settled.connect(lambda i: ev.append(("settled", i)))
        p.errorOccurred.connect(lambda t: ev.append(("error", t)))
        p.warning.connect(lambda t: ev.append(("warning", t)))
        p.playingChanged.connect(lambda b: ev.append(("playing", b)))

    def wait(self, condition, timeout: float = WAIT_S) -> bool:
        import qt_long_helpers
        return qt_long_helpers.wait_until(STATE["app"], condition, timeout)

    def kinds(self, *names) -> list:
        return [e for e in self.events if e[0] in names]

    def answered(self) -> bool:
        return any(e[0] in ("settled", "unavailable") for e in self.events)

    def close(self) -> None:
        self.player.close()


@unittest.skipUnless(HAVE_QT and HAVE_AV, "needs PySide6 with QtMultimedia and PyAV (the clip maker)")
class Base(unittest.TestCase):
    def setUp(self):
        from gazewake_qt import qt_player
        self.qt_player = qt_player
        for name, value in (("OPEN_TIMEOUT_MS", 2500), ("WATCHDOG_MS", 400)):
            patcher = mock.patch.object(qt_player, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.runs: list[Run] = []
        self.addCleanup(self._close_all)

    def _close_all(self):
        for r in self.runs:
            r.close()
            self.assertTrue(r.player.isReleased, "close() must release everything, also for a video that was refused")

    def start(self, name: str, video: bytes, **options) -> Run:
        run = Run(make_export(name, video), **options)
        self.runs.append(run)
        return run

    def assert_refused(self, run: Run, index: int, *, open_failure: bool = True) -> None:
        """The request for picture `index` was answered `unavailable` and then `settled`; the player says it has failed; no picture was ever shown; the open failure is told once."""
        self.assertTrue(run.wait(lambda: any(e[0] == "settled" for e in run.events)), f"no answer within {WAIT_S} s: {run.events}")
        self.assertTrue(run.player.failed, f"failed is False although every request must now be refused: {run.events}")
        self.assertTrue(run.player.failure, "failure must say why")
        self.assertEqual(run.kinds("frame"), [], "a picture was shown of a video that cannot be opened")
        order = [e[:2] for e in run.kinds("unavailable", "settled")]
        self.assertIn(("unavailable", index), order, order)
        self.assertLess(order.index(("unavailable", index)), [i for i, e in enumerate(order) if e[0] == "settled"][0], f"settled before the answer: {order}")
        if open_failure:
            told = [e for e in run.kinds("error") if e[1].startswith("The video cannot be opened") or e[1].startswith("The video did not start")]
            self.assertEqual(len(told), 1, f"the failure to open must be told once, not {len(told)} times: {run.kinds('error')}")

    def assert_later_requests_answered(self, run: Run) -> None:
        """Whatever is asked after the failure is answered at once, by `unavailable` and `settled`; nothing raises; play() says why it does not play."""
        from gazewake_qt.player import FrameTable
        at_100_ms = FrameTable(run.rec.frame_ms).index_at(100.0)
        for ask, index in ((lambda: run.player.seekToFrame(3), 3), (lambda: run.player.seekToTime(100.0), at_100_ms), (lambda: run.player.step(1), None)):
            before = len(run.events)
            ask()
            new = run.events[before:]
            self.assertTrue(any(e[0] == "unavailable" for e in new) and any(e[0] == "settled" for e in new), f"a later request was not answered: {new}")
            self.assertLess([e[0] for e in new].index("unavailable"), [e[0] for e in new].index("settled"))
            if index is not None:
                self.assertIn(("unavailable", index), new)
        before = len(run.events)
        run.player.play()
        run.player.pause()
        run.player.setSpeed(1.5)
        run.player.refresh()
        new = run.events[before:]
        self.assertEqual([e for e in new if e[0] == "playing"], [], f"play() on a refused video must not start playing: {new}")
        self.assertTrue(any(e[0] == "error" for e in new), "play() on a refused video must say why it does not play")


class QtAnswersAlone(Base):
    """The open timeout is made so long (60 s) that only Qt's own verdict (an error, or the status InvalidMedia, before the first picture) can answer within the waits of
    these tests (12 s): a player that ignores what Qt says fails them. With the 2.5 s of `Base` the open timeout answered anyway, and a player that ignored Qt's verdict
    (a mutant in memory: `_cannot_open` doing nothing) still passed 15 of the 16 tests that this file had."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(self.qt_player, "OPEN_TIMEOUT_MS", 60000)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_qts_verdict(self, run: Run) -> None:
        failure = run.player.failure
        self.assertTrue(failure.startswith("The video cannot be opened by Qt Multimedia"), f"the answer must come from what Qt said, not from the open timeout: {failure}")
        self.assertNotIn("did not start", failure)

    def refuse(self, name: str, video: bytes, *, index_is_fine: bool = False):
        if index_is_fine:                                                      # (what makes these inputs ones that only Qt can refuse: the index of the video says nothing against it)
            from gazewake_qt import mp4_info
            info = mp4_info.read_info(io.BytesIO(video))
            self.assertEqual(mp4_info.decoding_advice(info, N_FRAMES).errors, [], "the reader of the index must find nothing wrong with this video")
        run = self.start(name, video)
        run.player.seekToFrame(6)
        self.assert_refused(run, 6)
        self.assert_qts_verdict(run)
        self.assert_later_requests_answered(run)
        return run


class VideoThatQtReportsAsUnopenable(QtAnswersAlone):
    """Qt reports these itself (errorOccurred 'Could not open file' and the status InvalidMedia); the player must turn that into an answer."""

    def test_junk_bytes(self):
        self.refuse("junk", bytes(random.Random(3).getrandbits(8) for _ in range(200_000)))

    def test_an_empty_member(self):
        self.refuse("empty", b"")

    def test_a_file_that_has_a_header_but_no_index(self):
        good = STATE["good"]
        self.assertEqual(top_level_boxes(good[:32])[:1], ["ftyp"])
        self.refuse("noindex", good[:32])

    def test_a_codec_that_qts_ffmpeg_refuses(self):
        run = self.start("raw", raw_video_in_mov(N_FRAMES))
        run.player.seekToFrame(6)
        self.assert_refused(run, 6)
        self.assert_qts_verdict(run)
        self.assertTrue(any("codec" in e[1].lower() for e in run.kinds("error")), f"Qt's own reason is lost: {run.kinds('error')}")
        self.assert_later_requests_answered(run)

    def test_a_request_and_play_made_before_qt_has_answered_are_both_answered(self):
        run = self.start("junk2", bytes(random.Random(5).getrandbits(8) for _ in range(100_000)))
        run.player.seekToFrame(4)
        run.player.play()                                                       # (Qt has not said anything yet: this is the same turn of the event loop)
        run.player.seekToFrame(9)                                               # the newest request wins; it is the one that must be answered
        self.assertTrue(run.wait(lambda: any(e[0] == "settled" for e in run.events)), run.events)
        self.assertIn(("unavailable", 9), run.events)
        self.assertEqual(run.kinds("playing"), [("playing", True), ("playing", False)], "a player that was told to play must be told that it stopped")
        self.assertEqual(run.events.count(("unavailable", 9)), 1, "once for each request that was asked")

    def test_close_returns_and_may_be_called_twice(self):
        run = self.start("junk3", bytes(random.Random(7).getrandbits(8) for _ in range(50_000)))
        run.player.seekToFrame(1)
        self.assert_refused(run, 1)
        run.close()
        self.assertTrue(run.player.isReleased)
        run.close()
        self.assertEqual(run.kinds("frame"), [])


class VideoThatQtSaysNothingAbout(Base):
    """(Measured: Qt reports NOTHING for these, no error and no status that ends the open: the open timeout, 2.5 s here, is what answers.)"""

    def test_the_first_part_of_the_index_only(self):
        good = STATE["good"]
        self.assertEqual(top_level_boxes(good)[:2], ["ftyp", "moov"], "the made-up clip has its index first")
        run = self.start("halfmoov", good[:200])
        run.player.seekToFrame(6)
        self.assert_refused(run, 6)
        self.assertIn("did not start", run.player.failure)
        self.assert_later_requests_answered(run)


class VideoThatOnlyQtCanRefuse(QtAnswersAlone):
    """Videos whose INDEX is fine (the reader of gazewake_qt/mp4_info.py finds nothing wrong: they open, and are not refused by the frame-table check), but whose pictures Qt's
    decoder cannot make. Only what Qt says can refuse them. Every input is a valid MP4 that PyAV wrote, changed in a known place. (Measured on this PC: every codec that
    PyAV can write into an MP4 or MOV here, H.264 in 4:2:0, 4:2:2, 4:4:4 and RGB, H.265, VP9, AV1, ProRes and MJPEG, is opened by Qt: none of those is refused. 10 bit H.264
    opens, and the one request that was tried (picture 3) was answered `unavailable` without the player being `failed`; the cause was not looked at.)"""

    def first_sample(self) -> int:
        from gazewake_qt import mp4_info
        return int(mp4_info.read_info(io.BytesIO(STATE["good"])).sample_offsets[0])

    def with_entry(self, new: bytes) -> bytes:
        good = STATE["good"]
        at = good.find(b"stsd")
        p = good.find(b"avc1", at)
        self.assertGreater(at, 0)
        self.assertGreater(p, at)
        return good[:p] + new + good[p + 4:]

    def test_a_valid_index_over_a_payload_of_zeros(self):
        good, o = STATE["good"], self.first_sample()
        self.refuse("zeros", good[:o] + bytes(len(good) - o), index_is_fine=True)

    def test_a_valid_index_over_a_payload_of_random_bytes(self):
        good, o = STATE["good"], self.first_sample()
        self.refuse("noise", good[:o] + bytes(random.Random(11).getrandbits(8) for _ in range(len(good) - o)), index_is_fine=True)

    def test_a_sample_entry_for_a_codec_that_qt_has_no_decoder_for(self):
        run = self.refuse("nodecoder", self.with_entry(b"zzzz"))
        self.assertTrue(any("codec" in e[1].lower() or "decoder" in e[1].lower() for e in run.kinds("error")), f"Qt's own reason is lost: {run.kinds('error')}")

    def test_a_sample_entry_that_names_another_codec_than_the_stream_holds(self):
        for entry in (b"hvc1", b"mp4v", b"vp09"):                              # (H.264 pictures that are called H.265, MPEG-4 part 2 and VP9: the decoder is there, the data are not for it)
            self.refuse(f"wrong_{entry.decode()}", self.with_entry(entry))
            self.runs[-1].close()


@unittest.skipUnless(HAVE_QT and HAVE_AV, "needs PySide6 with QtMultimedia and PyAV")
class WhatQtSaysOnItsOwn(QtAnswersAlone):
    """Qt's two ways of saying that a video cannot be opened are each simulated alone (the real inputs above always make Qt send the error first, so one of the two
    routes could be removed without any real input noticing), and an error AFTER the first picture is shown not to be fatal."""

    def simulated(self, name: str, how: str) -> Run:
        from PySide6.QtCore import QTimer
        from PySide6.QtMultimedia import QMediaPlayer

        class Says(QMediaPlayer):
            def setSourceDevice(self, *args, **kwargs):
                def speak():
                    if how == "invalid status":
                        self.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.InvalidMedia)
                    else:
                        self.errorOccurred.emit(QMediaPlayer.Error.FormatError, "simulated")
                QTimer.singleShot(0, speak)
        with mock.patch.object(self.qt_player, "QMediaPlayer", Says):
            run = self.start(name, STATE["good"])
        run.player.seekToFrame(5)
        return run

    def test_the_status_invalid_media_alone_refuses_the_video(self):
        run = self.simulated("status_only", "invalid status")
        self.assert_refused(run, 5)
        self.assert_qts_verdict(run)
        self.assert_later_requests_answered(run)

    def test_an_error_alone_refuses_the_video_and_carries_qts_words(self):
        run = self.simulated("error_only", "error")
        self.assert_refused(run, 5)
        self.assert_qts_verdict(run)
        self.assertIn("simulated", run.player.failure)

    def test_an_error_after_the_first_picture_is_told_but_does_not_refuse_the_video(self):
        from PySide6.QtMultimedia import QMediaPlayer
        run = self.start("late_error", STATE["good"])
        run.player.seekToFrame(5)
        self.assertTrue(run.wait(lambda: ("settled", 5) in run.events), run.events)
        self.assertTrue(run.player.ready)
        run.player.media_player.errorOccurred.emit(QMediaPlayer.Error.ResourceError, "something about one place in the video")
        self.assertTrue(run.wait(lambda: any(e[0] == "error" and "something about one place" in e[1] for e in run.events)), "the message must reach errorOccurred")
        self.assertFalse(run.player.failed, "an error after the first picture is about one place in the video, not about the whole video")
        before = len(run.events)
        run.player.seekToFrame(30)
        self.assertTrue(run.wait(lambda: ("settled", 30) in run.events[before:]), run.events[before:])
        self.assertIn(("frame", 30), run.events[before:])


class VideoThatNeverAnswers(Base):
    """Qt says nothing at all (the open timeout is the only way out): simulated by a Qt player that ignores setSourceDevice."""

    def test_the_open_timeout_refuses_and_answers_the_request(self):
        from PySide6.QtMultimedia import QMediaPlayer

        class Silent(QMediaPlayer):
            def setSourceDevice(self, *args, **kwargs):
                pass
        with mock.patch.object(self.qt_player, "OPEN_TIMEOUT_MS", 400), mock.patch.object(self.qt_player, "QMediaPlayer", Silent):
            run = self.start("silent", STATE["good"])
            run.player.seekToFrame(7)
            self.assertEqual(run.events, [], "nothing can have been answered yet")
            self.assert_refused(run, 7)
            self.assertIn("did not start", run.player.failure)
            self.assert_later_requests_answered(run)


class OpenTimeoutDefaults(unittest.TestCase):
    @unittest.skipUnless(HAVE_QT, "PySide6 with QtMultimedia is not installed")
    def test_the_limits_that_the_program_runs_with_are_15_seconds_without_a_read_and_5_minutes_in_all(self):
        from gazewake_qt import qt_player
        self.assertEqual((qt_player.OPEN_TIMEOUT_MS, qt_player.OPEN_CAP_MS), (15000, 300000))
        self.assertEqual(qt_player.CLOCK.__name__, "monotonic", "the open is timed by the monotonic clock of the computer")

    @unittest.skipUnless(HAVE_QT, "PySide6 with QtMultimedia is not installed")
    def test_the_limits_are_told_in_plain_words(self):
        from gazewake_qt import qt_player
        span = qt_player._span
        self.assertEqual([span(300000), span(15000), span(300), span(60000), span(120000), span(90000)], ["5 minutes", "15 seconds", "0.3 seconds", "1 minute", "2 minutes", "90 seconds"])


class FakeClock:
    """The clock of the open timeout (`qt_player.CLOCK`) that a test advances by hand."""

    def __init__(self):
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def reader_class(plan):
    """A Qt player that does not open the video by itself: `plan(self, device, real_open)` is run when the player hands it the device (`real_open()` makes it open it for real)."""
    from PySide6.QtMultimedia import QMediaPlayer

    class Reader(QMediaPlayer):
        def setSourceDevice(self, device, *args, **kwargs):
            plan(self, device, lambda: QMediaPlayer.setSourceDevice(self, device, *args, **kwargs))
    return Reader


class OpenTimeoutPolicy(Base):
    """The open of a video is declared failed when NOTHING has been read from it for OPEN_TIMEOUT_MS (every read resets that: progress counts), or when no picture has
    arrived OPEN_CAP_MS after the start (a decoder that reads for ever). The limits are module values that these tests make small (300 ms and 3 s; the real ones are 15 s
    and 5 minutes) and the clock is one that they advance by hand, so nothing waits for real seconds."""

    def setUp(self):
        super().setUp()
        for name, value in (("OPEN_TIMEOUT_MS", 300), ("OPEN_CAP_MS", 3000)):
            patcher = mock.patch.object(self.qt_player, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.clock = FakeClock()
        patcher = mock.patch.object(self.qt_player, "CLOCK", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start_with(self, plan, name="policy"):
        with mock.patch.object(self.qt_player, "QMediaPlayer", reader_class(plan)):
            run = self.start(name, STATE["good"])
        return run

    def count_checks(self, run):
        """How often the open check of the player has run (it is wrapped on the instance): a test that wants to see that nothing happened waits until the check has run again."""
        calls = [0]
        original = run.player._check_open

        def counting():
            calls[0] += 1
            original()
        run.player._check_open = counting
        return calls

    def keep_reading(self, step: float, until_ticks: int | None, real_open=False):
        """A plan: every 50 ms a read from the device (which stamps its clock), then the clock moves on by `step` seconds; after `until_ticks` ticks the video is opened for real
        (`real_open`), or the reading stops (`until_ticks` given and not real_open), or it goes on for ever (None)."""
        from PySide6.QtCore import QTimer

        def plan(player, device, open_it):
            ticks = [0]
            timer = QTimer(player)
            timer.setInterval(50)

            def tick():
                ticks[0] += 1
                if until_ticks is not None and ticks[0] > until_ticks:
                    timer.stop()
                    if real_open:
                        open_it()
                    return
                device.seek(0)
                device.read(16)
                self.clock.t += step
            timer.timeout.connect(tick)
            timer.start()
        return plan

    def test_a_video_that_is_not_read_for_the_idle_time_fails_and_not_before(self):
        run = self.start_with(lambda player, device, open_it: None, "idle")
        calls = self.count_checks(run)
        run.player.seekToFrame(4)
        self.clock.t = 0.29                                                            # 290 ms since the last read: not yet
        self.assertTrue(run.wait(lambda: calls[0] >= 3, WAIT_S), "the check must have run three times (it runs again when the limit could be reached)")
        self.assertFalse(run.player.failed, "the idle limit has not been reached by the clock")
        self.clock.t = 0.31
        self.assertTrue(run.wait(lambda: run.player.failed, WAIT_S), run.events)
        self.assertIn("nothing was read from it for 0.3 seconds", run.player.failure)
        self.assertNotIn("still being read", run.player.failure)
        self.assert_refused(run, 4)

    def test_a_slow_but_steady_reader_is_not_refused_although_the_open_takes_longer_than_the_idle_time(self):
        # ten reads, 200 ms of the clock apart (limit 300 ms between reads): two seconds in all, far more than the idle limit, less than the cap; then the video opens for real
        run = self.start_with(self.keep_reading(0.2, 10, real_open=True), "steady")
        run.player.seekToFrame(4)
        self.assertTrue(run.wait(lambda: ("settled", 4) in run.events, WAIT_S), run.events)
        self.assertIn(("frame", 4), run.events)
        self.assertFalse(run.player.failed, run.player.failure)
        self.assertGreater(self.clock.t, 1.9, "the open took more than six times the idle limit by the clock")

    def test_a_reader_that_reads_for_a_while_and_then_stops_fails_after_the_idle_time_from_its_last_read(self):
        run = self.start_with(self.keep_reading(0.2, 5), "stops")
        run.player.seekToFrame(4)
        calls = self.count_checks(run)
        self.assertTrue(run.wait(lambda: self.clock.t >= 1.0, WAIT_S), "five reads were not made")
        seen = calls[0]
        self.assertTrue(run.wait(lambda: calls[0] >= seen + 2, WAIT_S), "the check must have run again")
        self.assertFalse(run.player.failed, "the last read was just now by the clock")
        self.clock.t += 0.31
        self.assertTrue(run.wait(lambda: run.player.failed, WAIT_S), run.events)
        self.assertIn("nothing was read from it", run.player.failure)
        self.assertLess(self.clock.t, 3.0, "this ended by the idle limit, not by the cap")

    def test_a_reader_that_never_stops_fails_at_the_cap_and_the_sentence_says_so(self):
        run = self.start_with(self.keep_reading(0.2, None), "endless")
        run.player.seekToFrame(4)
        self.assertTrue(run.wait(lambda: run.player.failed, WAIT_S), run.events)
        self.assertIn("no picture arrived within 3 seconds, although it was still being read", run.player.failure)
        self.assertNotIn("nothing was read", run.player.failure)
        self.assertGreaterEqual(self.clock.t, 3.0)
        self.assertLess(self.clock.t, 3.7, "it ended when the clock passed the cap, not much later")
        self.assert_refused(run, 4)

    def test_both_limits_hit_at_once_say_the_idle_one(self):
        run = self.start_with(lambda player, device, open_it: None, "both")
        run.player.seekToFrame(4)
        self.clock.t = 10.0
        self.assertTrue(run.wait(lambda: run.player.failed, WAIT_S), run.events)
        self.assertIn("nothing was read from it", run.player.failure)

    def test_the_device_stamps_its_reads_with_the_clock_and_a_read_that_returns_nothing_is_no_progress(self):
        from gazewake_qt import data
        from gazewake_qt.qt_device import ZipMemberDevice
        rec = data.load(make_export("stamp", STATE["good"]))
        dev = ZipMemberDevice(rec.video, clock=self.clock)
        try:
            self.assertEqual(dev.last_read, 0.0, "the device was made at clock time 0")
            self.clock.t = 1.5
            self.assertEqual(len(bytes(dev.read(10))), 10)
            self.assertEqual(dev.last_read, 1.5)
            self.clock.t = 2.5
            self.assertTrue(dev.seek(dev.size()))
            self.assertEqual(bytes(dev.read(10)), b"")
            self.assertEqual(dev.last_read, 1.5, "a read at the end of the video brought nothing")
        finally:
            dev.close()


class OpenTimeoutPolicyWithARealSlowDisk(Base):
    """A smoke test of the same policy with Qt really reading (a stand-in for a slow disk, a USB stick or a mapped network drive) and the clock of the computer, with the idle limit
    of 0.5 s and the cap of 30 s. Nothing sleeps: every read that Qt's thread makes waits for a permit that a timer of the GUI thread hands out every 100 ms (the policy itself is
    held by OpenTimeoutPolicy, with a clock that the test advances)."""

    def paced_source(self, *, interval_ms: int = 100, gate=None, free_reads: int = 10 ** 9):
        import threading
        from PySide6.QtCore import QTimer
        permits = threading.Semaphore(0)
        seen = {"reads": 0, "paced": 0}
        data = STATE["good"]

        class PacedFile(io.BytesIO):
            def read(self, n=-1):
                if threading.current_thread() is threading.main_thread():            # (the constructor of the player reads the index in the GUI thread: not paced)
                    return super().read(n)
                seen["reads"] += 1
                if gate is not None:                                                 # (the disk that stops: the first reads are free, then it does not answer until the gate is opened)
                    if seen["reads"] > free_reads:
                        gate.wait(20)                                                # (bounded, and the test opens the gate itself)
                else:
                    permits.acquire(timeout=20)                                      # (bounds a failure)
                    seen["paced"] += 1
                return super().read(n)
        if gate is None:
            timer = QTimer()
            timer.setInterval(interval_ms)
            timer.timeout.connect(permits.release)
            timer.start()
            self.addCleanup(timer.stop)
            self.addCleanup(lambda: [permits.release() for _ in range(1000)])        # (runs first: Qt's thread must not wait for a permit when the player is closed)
        return (lambda: PacedFile(data)), seen

    def open(self, source):
        for name, value in (("OPEN_TIMEOUT_MS", 500), ("OPEN_CAP_MS", 30000)):
            patcher = mock.patch.object(self.qt_player, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        player = self.qt_player.QtMultimediaPlayer(source, STATE["pts"])
        run = Run.__new__(Run)
        run.rec, run.events, run.player = None, [], player
        p, ev = player, run.events
        p.frameReady.connect(lambda i, img, ms: ev.append(("frame", i)))
        p.unavailable.connect(lambda i: ev.append(("unavailable", i)))
        p.settled.connect(lambda i: ev.append(("settled", i)))
        p.errorOccurred.connect(lambda t: ev.append(("error", t)))
        self.runs.append(run)
        return run

    def test_a_slow_disk_that_keeps_answering_is_not_refused(self):
        source, seen = self.paced_source()
        run = self.open(source)
        run.player.seekToFrame(4)
        self.assertTrue(run.wait(lambda: ("settled", 4) in run.events, WAIT_S), run.events)
        self.assertFalse(run.player.failed, run.player.failure)
        self.assertIn(("frame", 4), run.events)
        self.assertGreaterEqual(seen["paced"], 2, "Qt must have read through the slow source (else this proves nothing)")

    def test_a_disk_that_stops_answering_is_refused_after_the_idle_time_and_close_still_returns(self):
        import threading
        gate = threading.Event()
        self.addCleanup(gate.set)                                                      # (runs before the player is closed by the base class)
        source, seen = self.paced_source(gate=gate, free_reads=1)
        run = self.open(source)
        run.player.seekToFrame(4)
        self.assertTrue(run.wait(lambda: run.player.failed, WAIT_S), run.events)
        self.assertIn("nothing was read from it for 0.5 seconds", run.player.failure)
        self.assertGreaterEqual(seen["reads"], 2, "the disk must have answered once and then not again (Qt asked a second time and was not answered)")
        self.assert_refused(run, 4)
        gate.set()


class VideoThatIsOpenedButIncomplete(Base):
    """The index is in front of the pictures, so Qt opens these; a picture that is not in the file is `unavailable` after the seek limit, the others are shown, and the
    player stays usable (it has not `failed`)."""

    def check(self, name: str, video: bytes, early: int, missing: int, later: int):
        run = self.start(name, video)
        run.player.seekToFrame(early)
        self.assertTrue(run.wait(lambda: ("settled", early) in run.events), f"a picture that IS in the file was not shown: {run.events}")
        self.assertIn(("frame", early), run.events)
        before = len(run.events)
        run.player.seekToFrame(missing)
        self.assertTrue(run.wait(lambda: ("unavailable", missing) in run.events[before:]), f"the missing picture {missing} was never answered: {run.events[before:]}")
        self.assertTrue(run.wait(lambda: any(e[0] == "settled" for e in run.events[before:])), run.events[before:])
        self.assertEqual([e for e in run.events[before:] if e[0] == "frame" and e[1] == missing], [], "a picture that is not in the file was shown")
        self.assertFalse(run.player.failed, "an incomplete video is not refused as a whole")
        before = len(run.events)
        run.player.seekToFrame(later)
        self.assertTrue(run.wait(lambda: ("settled", later) in run.events[before:]), f"the player was not usable after the missing picture: {run.events[before:]}")
        self.assertIn(("frame", later), run.events[before:])

    def test_cut_at_30_percent(self):
        good = STATE["good"]
        self.check("cut30", good[:int(len(good) * 0.3)], early=3, missing=N_FRAMES - 1, later=3)        # (later: the picture shown before, from the cache: a cut at 30 % holds few pictures)

    def test_cut_at_90_percent(self):
        good = STATE["good"]
        self.check("cut90", good[:int(len(good) * 0.9)], early=5, missing=N_FRAMES - 1, later=6)


class CloseWhenTheConverterDoesNotEnd(Base):
    """close() is bounded: if the converter thread is stuck in a conversion (a hung toImage), close() returns after its time limit with `isReleased` False, and the player is
    released as soon as the thread does end (a QThread that is destroyed while it runs would make Qt abort the whole process, so it is never dropped)."""

    def test_close_returns_unreleased_and_a_late_end_of_the_thread_releases(self):
        import threading
        gate, entered, where = threading.Event(), threading.Event(), []
        real_qimage = self.qt_player.QImage

        def stuck_qimage(*args):                                                # the first thing the converter does for a picture is `QImage()`: it does not come back
            if not entered.is_set():
                where.append(threading.get_ident())
                entered.set()
                gate.wait(20)                                                    # (bounds a failure of this test; the test opens the gate itself)
            return real_qimage(*args)
        patcher = mock.patch.object(self.qt_player, "QImage", stuck_qimage)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(gate.set)                                               # (runs before the player is closed by the base class)
        run = self.start("stuck", STATE["good"])
        run.player.seekToFrame(5)
        self.assertTrue(run.wait(lambda: entered.is_set()), "a picture never reached the converter")
        self.assertNotEqual(where[0], threading.get_ident(), "the conversion must not run on the GUI thread")
        run.player.close(timeout_ms=1000)                                       # the converter is stuck: this must come back, not wait for ever
        self.assertFalse(run.player.isReleased, "released means that the converter thread has ended too")
        gate.set()
        self.assertTrue(run.wait(lambda: run.player.isReleased), "the player was never released after the converter thread ended")


class VideoThatPlaysAlthoughItLooksOdd(Base):
    def test_an_index_after_the_pictures_is_not_refused(self):
        video = moov_last(STATE["good"])
        names = top_level_boxes(video)
        self.assertLess(names.index("mdat"), names.index("moov"), f"the test video must have its index last: {names}")
        run = self.start("moovlast", video)
        run.player.seekToFrame(6)
        self.assertTrue(run.wait(lambda: ("settled", 6) in run.events), run.events)
        self.assertIn(("frame", 6), run.events)
        self.assertFalse(run.player.failed)


class BeforeThePlayerExists(unittest.TestCase):
    """What already says so, in plain words, before any player is made (data.load refuses; nothing for the player to do): documented here so that nobody expects the player to."""

    @unittest.skipUnless(HAVE_QT and HAVE_AV, "needs PySide6 with QtMultimedia and PyAV")
    def test_a_deflated_member_a_missing_member_and_two_videos_are_refused_by_the_loader(self):
        import synthetic
        from gazewake_qt import data
        wanted = {"compressed_video": "compressed", "no:video": "missing", "two_videos": "2 videos"}
        for fault, word in wanted.items():
            path = STATE["folder"] / f"fault_{fault.replace(':', '_')}.zip"
            synthetic.build_export_zip(path, video_bytes=STATE["good"], frame_times_ms=STATE["pts"], deflate=False, faults=(fault,))
            with self.assertRaises(data.LoadError, msg=fault) as caught:
                data.load(str(path))
            self.assertIn(word, str(caught.exception), fault)


@unittest.skipUnless(HAVE_QT and HAVE_AV, "needs PySide6 with QtMultimedia and PyAV")
class TheVideoSourceIsGone(Base):
    def test_the_zip_was_removed_after_the_recording_was_loaded_does_not_raise(self):
        from gazewake_qt import data
        path = make_export("removed", STATE["good"])
        rec = data.load(path)
        os.remove(path)
        run = Run.__new__(Run)                                                   # (Run loads the recording itself: here the loaded one outlives its file)
        run.rec, run.events = rec, []
        run.player = self.qt_player.QtMultimediaPlayer.from_recording(rec)      # must not raise
        p, ev = run.player, run.events
        p.unavailable.connect(lambda i: ev.append(("unavailable", i)))
        p.settled.connect(lambda i: ev.append(("settled", i)))
        p.errorOccurred.connect(lambda t: ev.append(("error", t)))
        p.frameReady.connect(lambda i, img, ms: ev.append(("frame", i)))
        self.runs.append(run)
        self.assertTrue(p.failed)
        self.assertIn("cannot be read", p.failure)
        p.seekToFrame(2)
        self.assertEqual([e for e in ev if e[0] in ("unavailable", "settled")][:2], [("unavailable", 2), ("settled", -1)], ev)
        self.assertTrue(run.wait(lambda: any(e[0] == "error" and e[1].startswith("The video cannot be read") for e in ev)), "the reason must reach errorOccurred, once the caller could connect")


@unittest.skipUnless(HAVE_QT and HAVE_AV, "needs PySide6 with QtMultimedia and PyAV")
class DeviceOfAZipThatWasCut(unittest.TestCase):
    """The device that Qt reads from must end where the file ends (this is what keeps Qt's demux thread from calling it in a tight loop for ever, see the next class)."""

    def test_the_device_ends_where_the_file_ends(self):
        from gazewake_qt import data
        from gazewake_qt.qt_device import ZipMemberDevice
        path = make_export("cutdevice", STATE["good"])
        rec = data.load(path)
        present = rec.video.size // 3
        with open(path, "r+b") as f:
            f.truncate(rec.video.offset + present)
        dev = ZipMemberDevice(rec.video)
        try:
            self.assertEqual(dev.size(), rec.video.size, "before anything is read the device believes the size the zip's index gave")
            got = bytes(dev.read(rec.video.size))
            self.assertEqual(len(got), present, "what the file holds is read")
            self.assertTrue(dev.atEnd(), "a read that came up short is the end of the video: atEnd() must say so (else Qt asks again at once, for ever)")
            self.assertEqual(dev.size(), present)
            self.assertEqual(dev.bytesAvailable(), 0)
            self.assertEqual(bytes(dev.read(100)), b"")
            self.assertFalse(dev.seek(present + 1), "a seek past the end of what exists fails")
            self.assertTrue(dev.seek(10))
            self.assertEqual(bytes(dev.read(5)), got[10:15], "what exists is still readable after a seek back")
        finally:
            dev.close()


@unittest.skipUnless(HAVE_QT and HAVE_AV, "needs PySide6 with QtMultimedia and PyAV")
class CloseOfAZipThatWasCut(unittest.TestCase):
    """In a CHILD process with a hard limit (the committed code made close() hang for ever here, so it must not run in the process of the tests): a zip that is cut after
    it was loaded; the request is answered, close() returns, the process ends by itself with code 0."""

    def test_close_returns_after_the_zip_was_cut(self):
        path = make_export("cutchild", STATE["good"])
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        root = os.environ.get("GAZEWAKE_QT_PACKAGE_ROOT", "")
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / "gazewake_qt" / "close_probe.py"), "case", "cut_zip", "--zip", path, "--platform", "offscreen"]
        if root:
            cmd += ["--package-root", root]                                       # (the mutation proof points this at a copy of the committed package)
        child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=str(ROOT), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            out, _ = child.communicate(timeout=40)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True)       # only the child this test started, by its process id
            else:
                child.kill()
            out, _ = child.communicate(timeout=20)
            self.fail("the child did not finish within 40 s (close() or the process exit hangs after a zip was cut):\n" + out.decode("utf-8", "replace")[-1500:])
        text = out.decode("utf-8", "replace")
        self.assertEqual(child.returncode, 0, text[-1500:])
        line = [ln for ln in text.splitlines() if ln.startswith("RESULT ")]
        self.assertTrue(line, text[-1500:])
        import json
        result = json.loads(line[-1][7:])
        self.assertTrue(result.get("answered"), result)
        self.assertTrue(result.get("all_released"), result)


# ---------------------------------------------------------------------------------------------------------- a video that is cut short
CUT_SPECS = {                                   # the recipes of gazewake_qt/qt_clips.py at a small size; the oracle is built from the WHOLE clip, the player gets a cut copy
    "neon_like": dict(recipe="neon_like", w=320, h=240, n=90, seed=1),
    "cloud_like": dict(recipe="cloud_like", w=320, h=240, n=90, seed=1),
    "cloud_like_b": dict(recipe="cloud_like_b", w=320, h=240, n=90, seed=1),             # B-frames: pictures are stored out of order
    "open_gop_like": dict(recipe="open_gop_like", w=320, h=240, n=90, seed=1),           # B-frames and an open GOP
}
CUT_FRACTIONS = (0.3, 0.6, 0.9)
BOUND_S = 3.0                                    # one request for a picture that is lost must be answered within this (a generous bound on a failure, not a speed: the
                                                 # committed player answered after 4 seeks of 8 s each)
CUT: dict = {}


def cut_clip(name: str):
    """(qt_bench.Clip with the oracle of the WHOLE clip, the bytes of the whole mp4), built once."""
    if name not in CUT:
        from gazewake_qt import qt_bench
        folder = STATE["folder"] / "cut"
        folder.mkdir(exist_ok=True)
        qt_bench.make_clip_files(folder, name, CUT_SPECS[name])
        clip = qt_bench.Clip(folder, name)
        clip.build_oracle(random.Random(5))
        CUT[name] = (clip, (folder / f"{name}.mp4").read_bytes())
    return CUT[name]


def truth_lost(mp4: bytes, cut: int, open_gop: bool) -> tuple[list, int | None]:
    """Which pictures (by their number in the shown order) cannot be decoded from the first `cut` bytes of `mp4`, worked out from PyAV's packets (an independent source:
    not from gazewake_qt/mp4_info.py). A packet is present when it ends at or before the start of the first packet that is not completely inside the first `cut` bytes;
    a picture is lost when its packet, or any packet from the key frame that starts its group of pictures up to it (in stream order), is not present; in a video with an open
    GOP also when a packet of the group before is not. Returns (lost flags, that start or None)."""
    import av
    import io
    with av.open(io.BytesIO(mp4)) as c:
        vs = c.streams.video[0]
        packets = [(p.pos, p.size, p.is_keyframe, p.pts) for p in c.demux(vs) if p.size > 0]
    n = len(packets)
    broken = [pos for pos, size, _k, _p in packets if pos + size > cut]
    end = min(broken) if broken else None
    present = [end is None or pos + size <= end for pos, size, _k, _p in packets]
    keys = [i for i, p in enumerate(packets) if p[2]]
    if not keys or keys[0] != 0:
        keys = [0] + keys
    decodable = [False] * n
    previous_whole = True
    for k, stop in zip(keys, keys[1:] + [n]):
        run = previous_whole if open_gop else True
        for s in range(k, stop):
            run = run and present[s]
            decodable[s] = run
        previous_whole = all(present[k:stop])
    order = sorted(range(n), key=lambda s: packets[s][3])
    return [not decodable[s] for s in order], end


def make_cut_export(name: str, video: bytes, table) -> str:
    import synthetic
    path = STATE["folder"] / f"{name}.zip"
    synthetic.build_export_zip(path, video_bytes=video, frame_times_ms=list(table), deflate=False)
    return str(path)


class CutRun(Run):
    """A Run that also keeps the pictures and `finished`."""

    def __init__(self, zip_path: str, **options):
        super().__init__(zip_path, **options)
        self.images: list = []
        self.player.frameReady.connect(lambda i, img, ms: self.images.append((i, img)))
        self.player.finished.connect(lambda: self.events.append(("finished", -1)))


@unittest.skipUnless(HAVE_QT and HAVE_AV, "needs PySide6 with QtMultimedia and PyAV (the clip maker and the oracle)")
class CutBase(unittest.TestCase):
    """No patched time limits here: what these tests prove is what the player does with the limits it really has (WATCHDOG_MS 8 s, four seeks a goal)."""

    def setUp(self):
        self.runs: list[CutRun] = []
        self.addCleanup(self._close_all)

    def _close_all(self):
        for r in self.runs:
            r.close()
            self.assertTrue(r.player.isReleased, "close() must release everything, also after a video that is cut short")

    def start_cut(self, name: str, fraction: float, tag: str = "") -> tuple["CutRun", list, tuple]:
        clip, mp4 = cut_clip(name)
        cut = int(len(mp4) * fraction)
        lost, end = truth_lost(mp4, cut, name == "open_gop_like")
        run = CutRun(make_cut_export(f"cut_{name}_{int(fraction * 100)}{tag}", mp4[:cut], clip.table))
        self.runs.append(run)
        return run, lost, (clip, mp4, cut, end)

    def request(self, run: CutRun, j: int, bound: float = WAIT_S) -> list:
        """Ask for picture j, wait for `settled`, return what happened."""
        before = len(run.events)
        run.player.seekToFrame(j)
        self.assertTrue(run.wait(lambda: any(e[0] == "settled" for e in run.events[before:]), bound), f"picture {j} was not answered within {bound} s: {run.events[before:]}")
        return run.events[before:]

    def assert_intact_picture(self, run: CutRun, clip, j: int) -> None:
        from gazewake_qt import qt_bench
        new = self.request(run, j)
        self.assertEqual([e for e in new if e[0] in ("frame", "unavailable")], [("frame", j)], f"picture {j} is in the part of the file that exists: {new}")
        self.assertEqual([e for e in new if e[0] == "error"], [], f"nothing may be reported while a picture that exists is shown (the device ends where the complete part ends): {new}")
        image = [img for i, img in run.images if i == j][-1]
        c = qt_bench.check_picture(clip, image, j)
        self.assertTrue(c["number_ok"], f"picture {j} shows the number {c['number']}")
        self.assertTrue(c["nearest_ok"], f"a neighbouring picture of the oracle is nearer to what picture {j} shows")
        self.assertLessEqual(c["mad"], 3.0, f"picture {j} differs from the oracle by {c['mad']:.2f}")

    def assert_lost_picture(self, run: CutRun, j: int) -> None:
        stats = run.player.stats
        seeks, timeouts = stats.seeks, stats.timeouts
        new = self.request(run, j, BOUND_S)
        self.assertEqual([e for e in new if e[0] in ("frame", "unavailable")], [("unavailable", j)], f"picture {j} is beyond the end of the file: {new}")
        kinds = [e[0] for e in new]
        self.assertLess(kinds.index("unavailable"), kinds.index("settled"), "settled before the answer")
        self.assertEqual((stats.seeks, stats.timeouts), (seeks, timeouts), "a picture that cannot exist is answered without a seek and without waiting for a timeout")
        errors = [e[1] for e in new if e[0] == "error"]
        self.assertTrue(errors and all("cut short" in t for t in errors), f"the only thing told is the reason, in plain words: {errors}")

    def assert_only_our_words(self, run: CutRun) -> None:
        """Qt itself never said anything about this video: every text that reached errorOccurred is the player's own reason for a lost picture."""
        foreign = [e[1] for e in run.events if e[0] == "error" and "cut short" not in e[1]]
        self.assertEqual(foreign, [], "Qt's demuxer must see the end of a video, not half a picture: it must report nothing")


class CutShortVideos(CutBase):
    """The index of these videos is intact (it comes first) but the pictures stop: the file was cut at 30, 60 and 90 % of its length (those tests are made below the class).
    These run in this process, in the default decoding mode."""

    def test_the_whole_video_is_not_touched(self):
        for name in ("neon_like", "cloud_like", "cloud_like_b"):
            clip, mp4 = cut_clip(name)
            lost, end = truth_lost(mp4, len(mp4), name == "open_gop_like")
            self.assertEqual((sum(lost), end), (0, None))
            run = CutRun(make_cut_export(f"whole_{name}", mp4, clip.table))
            self.runs.append(run)
            for j in (0, 17, len(lost) - 1, 42):
                self.assert_intact_picture(run, clip, j)
            self.assertEqual([w for w in run.player.warnings if "cut short" in w], [], "a whole video must not say that it was cut short")
            self.assertEqual(run.kinds("unavailable"), [])

    def test_a_cut_video_says_once_that_it_was_cut_short(self):
        run, lost, _ = self.start_cut("cloud_like", 0.6)
        self.assertTrue(run.wait(lambda: any(e[0] == "warning" for e in run.events)), run.events)
        told = [e[1] for e in run.kinds("warning") if "cut short" in e[1]]
        self.assertEqual(len(told), 1, run.kinds("warning"))
        self.assertEqual(len([w for w in run.player.warnings if "cut short" in w]), 1)
        self.assertIn(str(lost.index(True)), told[0], "the warning names the first picture that is lost")

    def test_a_request_for_a_lost_picture_made_before_anything_has_opened_is_answered_at_once(self):
        run, lost, _ = self.start_cut("cloud_like", 0.6)
        self.assertEqual(run.events, [], "nothing can have happened before the event loop has run")
        j = lost.index(True) + 5
        run.player.seekToFrame(j)
        self.assertTrue(run.wait(lambda: any(e[0] == "settled" for e in run.events), BOUND_S), run.events)
        self.assertIn(("unavailable", j), run.events)
        self.assertEqual(run.player.stats.seeks, 0)

    def test_a_burst_of_requests_the_newest_wins_and_the_one_in_progress_is_finished(self):
        run, lost, (clip, mp4, cut, end) = self.start_cut("cloud_like", 0.6)
        a, b, c = 10, lost.index(True) + 3, 20
        self.assertTrue(run.wait(lambda: run.player.ready and run.player.isSettled), "the video must have opened (a request made before that is not started, so a newer one replaces it)")
        run.events.clear()                                                        # (the player says `settled` once, when the first picture has opened it and nothing was asked)
        # intact, lost, intact with no waiting between them: the first is finished and shown, the middle one is replaced by the newest, which is shown, one settled at the end
        run.player.seekToFrame(a)
        run.player.seekToFrame(b)
        run.player.seekToFrame(c)
        self.assertTrue(run.wait(lambda: ("settled", c) in run.events), run.events)
        import qt_long_helpers
        qt_long_helpers.drain(STATE["app"], 5)                                    # (anything else that is already on its way is delivered now)
        frames = [e[1] for e in run.events if e[0] == "frame"]
        self.assertEqual(frames, [a, c], run.events)
        self.assertEqual([e for e in run.events if e[0] == "settled"], [("settled", c)], "exactly one settled, after the newest request")
        self.assertEqual(run.kinds("unavailable"), [], "a request that was replaced by a newer one is not answered")

    def test_the_lost_request_that_comes_last_is_answered_after_the_one_in_progress_and_before_settled(self):
        run, lost, _ = self.start_cut("cloud_like", 0.6)
        a, b = 10, lost.index(True) + 3
        self.assertTrue(run.wait(lambda: run.player.ready and run.player.isSettled), "the video must have opened (a request made before that is not started, so a newer one replaces it)")
        run.events.clear()                                                        # (the player says `settled` once, when the first picture has opened it and nothing was asked)
        run.player.seekToFrame(a)
        run.player.seekToFrame(b)
        self.assertTrue(run.wait(lambda: any(e[0] == "settled" for e in run.events), BOUND_S + WAIT_S), run.events)
        kinds = [(e[0], e[1]) for e in run.events if e[0] in ("frame", "unavailable", "settled")]
        self.assertEqual(kinds, [("frame", a), ("unavailable", b), ("settled", a)], "the picture in progress, then the answer to the newest request, then settled (the picture shown is a)")

    def test_a_request_for_a_lost_picture_during_play_is_refused_and_playing_goes_on(self):
        run, lost, (clip, mp4, cut, end) = self.start_cut("cloud_like", 0.6)
        j = lost.index(True) + 2
        self.assert_intact_picture(run, clip, 3)
        run.events.clear()
        run.player.play()
        self.assertTrue(run.wait(lambda: len(run.kinds("frame")) >= 3), run.events)
        run.player.seekToFrame(j)
        self.assertTrue(run.wait(lambda: ("unavailable", j) in run.events, BOUND_S), run.events)
        self.assertTrue(run.player.playing, "the refusal of a picture does not stop playing")
        seen = len(run.kinds("frame"))
        self.assertTrue(run.wait(lambda: len(run.kinds("frame")) >= seen + 3), "playing went on")
        run.player.pause()
        self.assertTrue(run.wait(lambda: run.player.isSettled, WAIT_S), run.events)
        self.assertEqual([e for e in run.events if e[0] == "frame" and lost[e[1]]], [])
        self.assert_only_our_words(run)

    def test_playing_to_the_cut_ends_on_the_last_picture_that_exists(self):
        run, lost, (clip, mp4, cut, end) = self.start_cut("cloud_like", 0.6)
        last = max(j for j in range(len(lost)) if not lost[j])
        self.assert_intact_picture(run, clip, last - 8)
        run.events.clear()
        run.player.play()
        self.assertTrue(run.wait(lambda: ("finished", -1) in run.events, WAIT_S), f"playing never reached the end of the video: {run.events[-6:]}")
        self.assertEqual(run.kinds("playing")[-1], ("playing", False))
        self.assertEqual(run.player.shown, last, "the picture that stays is the last one that exists")
        self.assertEqual([e for e in run.events if e[0] == "frame" and lost[e[1]]], [])
        self.assertFalse(run.player.failed)
        self.assert_only_our_words(run)

    def test_every_picture_of_the_lost_part_gets_a_reason_through_the_player_too(self):
        run, lost, _ = self.start_cut("neon_like", 0.6)
        j = lost.index(True)
        self.assertEqual(run.player.unavailable_reason(j), "the video file ends here: it was cut short")
        self.assertIsNone(run.player.unavailable_reason(0))
        self.assertIsNone(run.player.unavailable_reason(len(lost) + 5), "a number that is not a picture has no reason")

    def test_a_cut_that_leaves_not_one_picture_refuses_the_video_at_once_with_the_reason(self):
        import av
        import io
        clip, mp4 = cut_clip("cloud_like")
        with av.open(io.BytesIO(mp4)) as c:
            first = next(p.pos for p in c.demux(c.streams.video[0]) if p.size > 0)
        run = CutRun(make_cut_export("cut_everything", mp4[:first + 10], clip.table))        # (the index is whole, the first picture is not: no picture can be shown)
        self.runs.append(run)
        run.player.seekToFrame(4)
        self.assertTrue(run.wait(lambda: any(e[0] == "settled" for e in run.events), BOUND_S), f"no answer within {BOUND_S} s: {run.events}")
        self.assertTrue(run.player.failed)
        self.assertIn("cut short", run.player.failure)
        self.assertIn(("unavailable", 4), run.events)
        self.assertEqual(run.kinds("frame"), [])

    def test_a_zip_that_was_cut_after_it_was_loaded_is_the_same_case(self):
        from gazewake_qt import data, qt_player
        clip, mp4 = cut_clip("cloud_like")
        path = make_cut_export("zipcut", mp4, clip.table)
        rec = data.load(path)
        cut = int(len(mp4) * 0.6)
        with open(path, "r+b") as f:
            f.truncate(rec.video.offset + cut)                                       # (the member claims more bytes than the file has: data.load would refuse this zip now)
        lost, end = truth_lost(mp4, cut, False)
        run = CutRun.__new__(CutRun)
        run.rec, run.events, run.images = rec, [], []
        run.player = qt_player.QtMultimediaPlayer.from_recording(rec)
        p, ev = run.player, run.events
        p.frameReady.connect(lambda i, img, ms: (ev.append(("frame", i)), run.images.append((i, img))))
        p.unavailable.connect(lambda i: ev.append(("unavailable", i)))
        p.settled.connect(lambda i: ev.append(("settled", i)))
        p.errorOccurred.connect(lambda t: ev.append(("error", t)))
        self.runs.append(run)
        for j in (3, 40, lost.index(True) - 1):
            self.assert_intact_picture(run, clip, j)
        for j in (lost.index(True), len(lost) - 1):
            self.assert_lost_picture(run, j)

    def test_the_index_itself_cut_away_stays_refused(self):
        video = moov_last(STATE["good"])
        self.assertLess(top_level_boxes(video).index("mdat"), top_level_boxes(video).index("moov"))
        cut = video[:int(len(video) * 0.9)]
        self.assertNotIn("moov", top_level_boxes(cut), "the cut must have taken the index with it")
        path = STATE["folder"] / "cut_moovlast.zip"
        import synthetic
        synthetic.build_export_zip(path, video_bytes=cut, frame_times_ms=STATE["pts"], deflate=False)
        run = CutRun(str(path))
        self.runs.append(run)
        run.player.seekToFrame(6)
        self.assertTrue(run.wait(lambda: any(e[0] == "settled" for e in run.events), WAIT_S), run.events)
        self.assertTrue(run.player.failed, "a video without its index cannot be played")
        self.assertIn(("unavailable", 6), run.events)
        self.assertEqual(run.kinds("frame"), [])


def _make_cut_tests(cls, cases):
    """One test for each (recipe, fraction of the file that is kept) in `cases`: every picture that exists is asked for (in a shuffled order, with requests for pictures that do
    not exist in between) and judged by its content; every request for a lost picture must be answered at once, by `unavailable`, without a seek and without a timeout."""
    def maker(name, fraction):
        def test(self):
            run, lost, (clip, mp4, cut, end) = self.start_cut(name, fraction)
            n = len(lost)
            intact = [j for j in range(n) if not lost[j]]
            gone = [j for j in range(n) if lost[j]]
            self.assertTrue(intact and gone, f"the cut must leave both parts: {len(intact)} intact, {len(gone)} lost")
            rng = random.Random(f"{name}{fraction}")
            sample_lost = sorted(set(rng.sample(gone, min(len(gone), 12)) + [gone[0], gone[-1]]))
            sequence = [(j, False) for j in intact] + [(j, True) for j in sample_lost]
            rng.shuffle(sequence)
            for j, is_lost in sequence:
                if is_lost:
                    self.assert_lost_picture(run, j)
                else:
                    self.assert_intact_picture(run, clip, j)
            self.assertFalse(run.player.failed, f"a video that is cut short is not refused as a whole: {run.player.failure}")
            self.assertEqual([e for e in run.events if e[0] == "frame" and lost[e[1]]], [], "a picture that cannot exist was shown")
            self.assert_only_our_words(run)
        return test
    for name, fraction in cases:
        setattr(cls, f"test_{name}_cut_at_{int(fraction * 100)}_percent_every_intact_picture_is_exact_and_every_lost_one_is_answered_at_once", maker(name, fraction))


_make_cut_tests(CutShortVideos, [(name, fraction) for name in ("neon_like", "cloud_like", "cloud_like_b") for fraction in CUT_FRACTIONS])


@unittest.skipUnless(os.environ.get("GAZEWAKE_QT_SOFTWARE"), "runs in the child process of CutShortVideosBySoftware (Qt decodes by software there)")
class CutShortInSoftware(CutBase):
    """The open-GOP clip is refused by design in a process that already decodes on the graphics card, so it is cut in a process that decodes by software (Qt makes that
    choice once per process); the other recipes are cut there too."""

    def test_this_process_decodes_by_software(self):
        run, lost, (clip, mp4, cut, end) = self.start_cut("cloud_like", 0.6)
        self.assert_intact_picture(run, clip, 5)
        self.assertEqual(run.player.decoding, "software")


_make_cut_tests(CutShortInSoftware, [("open_gop_like", fraction) for fraction in CUT_FRACTIONS] + [("cloud_like_b", 0.6), ("neon_like", 0.6), ("cloud_like", 0.3)])


@unittest.skipUnless(HAVE_QT and HAVE_AV, "needs PySide6 with QtMultimedia and PyAV")
class CutShortVideosBySoftware(unittest.TestCase):
    def test_the_cut_videos_in_a_process_that_decodes_by_software(self):
        env = dict(os.environ)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["GAZEWAKE_QT_SOFTWARE"] = "1"
        child = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "CutShortInSoftware"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                 cwd=str(ROOT), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            out, _ = child.communicate(timeout=300)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True)       # only the child this test started, by its process id
            else:
                child.kill()
            out, _ = child.communicate(timeout=20)
            self.fail("the child did not finish within 300 s:\n" + out.decode("utf-8", "replace")[-2500:])
        text = out.decode("utf-8", "replace")
        tail = text[-2500:]
        self.assertEqual(child.returncode, 0, tail)
        self.assertRegex(text, r"Ran [4-9] tests|Ran \d{2,} tests", "the child must have run its tests: " + tail)
        self.assertNotRegex(text, r"skipped=", "the child must have run its tests, not skipped them: " + tail)


if __name__ == "__main__":
    unittest.main(verbosity=2)
