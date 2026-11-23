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
Needs PySide6 with QtMultimedia and PyAV; skipped without them (the default Python of the repository suites has neither).
Run:   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_qt_player_failures.py
"""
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


class VideoThatQtReportsAsUnopenable(Base):
    """Qt reports these itself (errorOccurred 'Could not open file' and the status InvalidMedia); the player must turn that into an answer."""

    def refuse(self, name: str, video: bytes):
        run = self.start(name, video)
        run.player.seekToFrame(6)
        self.assert_refused(run, 6)
        self.assert_later_requests_answered(run)
        return run

    def test_junk_bytes(self):
        self.refuse("junk", bytes(random.Random(3).getrandbits(8) for _ in range(200_000)))

    def test_an_empty_member(self):
        self.refuse("empty", b"")

    def test_a_file_that_has_a_header_but_no_index(self):
        good = STATE["good"]
        self.assertEqual(top_level_boxes(good[:32])[:1], ["ftyp"])
        self.refuse("noindex", good[:32])

    def test_the_first_part_of_the_index_only(self):
        """(Measured: Qt reports NOTHING for this one, no error and no status change: the open timeout, 2.5 s here, is what answers.)"""
        good = STATE["good"]
        self.assertEqual(top_level_boxes(good)[:2], ["ftyp", "moov"], "the made-up clip has its index first")
        self.refuse("halfmoov", good[:200])

    def test_a_codec_that_qts_ffmpeg_refuses(self):
        run = self.start("raw", raw_video_in_mov(N_FRAMES))
        run.player.seekToFrame(6)
        self.assert_refused(run, 6)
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
