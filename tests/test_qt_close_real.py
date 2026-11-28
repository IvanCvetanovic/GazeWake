"""Tests of close() and of the exit of the process for the Qt Multimedia player on the REAL platform plugin (Windows: "windows"; there is no window: a QGuiApplication only).

Why a separate file: on the real Windows platform plugin `QtMultimediaPlayer.close()` never returned, and neither did the exit of the process, in every run in which a picture
had been converted before; on the offscreen platform it always returned, so no test of the other files could see it. The cause (gazewake_qt/README.txt, "close() on the
real Windows platform"): the picture conversion ran on a Python thread, `QVideoFrame.toImage()` made Qt Multimedia create a thread-local D3D11 object for that thread, and
when a thread that Qt does not own ends, Qt destroys that object inside the loader lock, where the graphics driver waits for one of its own threads, which needs the same lock.
The fix is that the conversion runs on a QThread of Qt's.

Every case runs gazewake_qt/close_probe.py in a CHILD process with a hard limit of 25 seconds, with the real platform plugin (QT_QPA_PLATFORM removed). A child that overruns
is killed with `taskkill /F /T` by its own process id (never by name: other jobs may run Python on the same PC) and the case FAILS: a timeout is a failure, never a skip.
The test is skipped, with the reason printed, only when no real platform plugin can be started: a probe child prints QGuiApplication.platformName(), and "offscreen" or a
child that cannot start (no interactive session) means skip. It is also skipped without PySide6 with QtMultimedia and PyAV (which makes the made-up export), as the other
Qt tests are, so on the default Python of the repository suites it skips cleanly.

What each case proves is in the docstring of gazewake_qt/close_probe.py. The cases that FAIL on the committed code (measured, with the committed package put in front by
GAZEWAKE_QT_PACKAGE_ROOT): every case in which a picture was converted before close() (seek_close, play_close, pending_close, close_twice, quit_close, factory,
audio_close, the cycles). `open_close` (no picture yet), `unclosed` and `dropped` passed on the committed code too: they are here as regression guards of the new thread (a
QThread that is destroyed while it runs makes Qt abort the process).
Mutation proof: set GAZEWAKE_QT_PACKAGE_ROOT to a folder that holds a copy of the committed package (`git show HEAD:gazewake_qt/<file>` for every file) and run this file;
it must fail within its time limits, not hang.
Run:   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_qt_close_real.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
PROBE = ROOT / "gazewake_qt" / "close_probe.py"
CHILD_TIMEOUT_S = 25
PACKAGE_ROOT = os.environ.get("GAZEWAKE_QT_PACKAGE_ROOT", "")        # a folder with another copy of the gazewake_qt package (the mutation proof)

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

STATE: dict = {"skip": "", "children": []}


class ChildResult:
    def __init__(self, returncode, text, timed_out, seconds):
        self.returncode, self.text, self.timed_out, self.seconds = returncode, text, timed_out, seconds
        lines = [ln for ln in text.splitlines() if ln.startswith("RESULT ")]
        self.result = json.loads(lines[-1][7:]) if lines else None


def run_child(args, timeout: float = CHILD_TIMEOUT_S) -> ChildResult:
    """Run the probe with the real platform plugin; kill it (and its children) by its own process id when it overruns."""
    import time
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(PROBE)] + list(args)
    if PACKAGE_ROOT and args and args[0] == "case":
        cmd += ["--package-root", PACKAGE_ROOT]
    env = dict(os.environ)
    env.pop("QT_QPA_PLATFORM", None)
    t0 = time.perf_counter()
    child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=str(ROOT), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    STATE["children"].append(child)
    try:
        out, _ = child.communicate(timeout=timeout)
        return ChildResult(child.returncode, out.decode("utf-8", "replace"), False, time.perf_counter() - t0)
    except subprocess.TimeoutExpired:
        kill_tree(child)
        out, _ = child.communicate(timeout=20)
        return ChildResult(None, out.decode("utf-8", "replace"), True, time.perf_counter() - t0)


def kill_tree(child) -> None:
    if child.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True)       # this child and what it started, by process id
    else:
        child.kill()


def setUpModule():
    home = tempfile.TemporaryDirectory(prefix="gw_closereal_home_")
    unittest.addModuleCleanup(home.cleanup)
    env = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": home.name})       # the children inherit it: nothing of these tests reaches the person's own folder
    env.start()
    unittest.addModuleCleanup(env.stop)
    if not (HAVE_QT and HAVE_AV):
        STATE["skip"] = "needs PySide6 with QtMultimedia and PyAV (the made-up export is encoded with PyAV)"
        print(f"\ntest_qt_close_real: SKIPPED - {STATE['skip']}", file=sys.stderr, flush=True)
        return
    first = run_child(["platform"], timeout=CHILD_TIMEOUT_S)
    if first.timed_out or first.returncode != 0 or first.result is None:
        STATE["skip"] = ("the real platform plugin could not be started here (no interactive session?): "
                         + ("it did not start within %d s" % CHILD_TIMEOUT_S if first.timed_out else f"exit code {first.returncode}: {first.text[-300:].strip()}"))
    elif first.result.get("platform") == "offscreen":
        STATE["skip"] = "QGuiApplication.platformName() is 'offscreen' here: there is no real platform plugin to test"
    else:
        STATE["platform"] = first.result.get("platform")
    if STATE["skip"]:
        print(f"\ntest_qt_close_real: SKIPPED - {STATE['skip']}", file=sys.stderr, flush=True)
        return
    import qt_long_helpers
    tmp = tempfile.TemporaryDirectory(prefix="gw_closereal_")
    STATE["tmp"] = tmp
    STATE["zip"] = str(Path(tmp.name) / "made-up.zip")
    qt_long_helpers.neon_like_export(STATE["zip"], n_frames=150, size=(320, 240))


def tearDownModule():
    for child in STATE["children"]:
        kill_tree(child)
    if "tmp" in STATE:
        STATE["tmp"].cleanup()


class RealPlatformCase(unittest.TestCase):
    def setUp(self):
        if STATE["skip"]:
            self.skipTest(STATE["skip"])

    def probe(self, case: str, *, cycles: int = 1, hardware: str = "default", audio: str = "off") -> dict:
        """One fresh process: the probe's case, its result as a dict. A timeout, a bad exit code or a result that says something went wrong fails the test."""
        args = ["case", case, "--zip", STATE["zip"], "--cycles", str(cycles), "--hardware", hardware, "--audio", audio]
        child = run_child(args)
        label = f"{case} (cycles {cycles}, {hardware} decoding, audio {audio})"
        self.assertFalse(child.timed_out, f"{label}: the child did not finish within {CHILD_TIMEOUT_S} s and was killed (a hung close() or a process that cannot exit):\n{child.text[-2500:]}")
        self.assertEqual(child.returncode, 0, f"{label}: exit code {child.returncode}:\n{child.text[-2500:]}")
        self.assertIsNotNone(child.result, f"{label}: no RESULT line:\n{child.text[-2500:]}")
        result = child.result
        self.assertNotEqual(result.get("platform"), "offscreen", f"{label}: the child ran on the offscreen platform: this test is about the real one")
        expected = Path(PACKAGE_ROOT or ROOT) / "gazewake_qt"
        self.assertEqual(os.path.normcase(os.path.abspath(result.get("package", ""))), os.path.normcase(os.path.abspath(expected)), f"{label}: the child used another package than asked for")
        if "closes" in result:
            self.assertTrue(result.get("all_released"), f"{label}: close() returned but something was not released: {result}")
            self.assertLess(result.get("max_close_seconds", 99), 5.0, f"{label}: a close() took longer than 5 s (it waits for Qt's objects; it is a few milliseconds when nothing is wrong): {result}")
        return result

    def cycles(self, case: str, n: int, **kw) -> dict:
        result = self.probe(case, cycles=n, **kw)
        self.assertEqual(result.get("cycles_ok"), n, f"{case}: not every cycle got what it waited for (a picture): {result}")
        self.assertGreaterEqual(result.get("closes", 0), n, result)
        return result


class CloseOnTheRealPlatform(RealPlatformCase):
    """Each case in a fresh process, in software decoding (QT_FFMPEG_DECODING_HW_DEVICE_TYPES=none) and in Qt's default decoding."""

    def each_mode(self, case: str, **kw):
        for hardware in ("default", "software"):
            with self.subTest(hardware=hardware):
                self.cycles(case, 1, hardware=hardware, **kw)

    def test_open_and_close_at_once(self):
        self.each_mode("open_close")

    def test_open_seek_close(self):
        self.each_mode("seek_close")

    def test_open_play_close(self):
        self.each_mode("play_close")

    def test_close_with_a_pending_seek_and_steps(self):
        self.each_mode("pending_close")

    def test_close_twice(self):
        self.each_mode("close_twice")

    def test_with_the_audio_output_that_is_muted(self):
        self.each_mode("audio_close", audio="muted")

    def test_the_player_made_by_the_factory_from_a_loaded_recording(self):
        self.each_mode("factory")

    def test_the_main_window_that_is_closed_the_way_a_person_closes_it(self):
        """The window (made with WA_DontShowOnScreen: nothing appears on the desktop) with the controller, the views and the Qt Multimedia player; its closeEvent closes the player."""
        for hardware in ("default", "software"):
            with self.subTest(hardware=hardware):
                result = self.probe("window", hardware=hardware)
                self.assertTrue(result.get("picture") and result.get("played"), f"the window did not show pictures: {result}")
                self.assertEqual(result.get("player_kind"), "qtmm", result)

    def test_a_few_more_fresh_processes(self):
        for k in range(3):
            for case in ("seek_close", "play_close"):
                with self.subTest(case=case, run=k):
                    self.cycles(case, 1)


class ConsecutiveCycles(RealPlatformCase):
    def test_30_open_seek_close_cycles_in_one_process(self):
        self.cycles("seek_close", 30)

    def test_30_cycles_in_software_decoding(self):
        self.cycles("pending_close", 30, hardware="software")


class ExitOfTheProcess(RealPlatformCase):
    def test_the_application_quits_without_a_close_and_the_player_closes_itself(self):
        for hardware in ("default", "software"):
            with self.subTest(hardware=hardware):
                result = self.probe("quit_close", hardware=hardware)
                self.assertEqual(result.get("exec_code"), 0, result)
                self.assertTrue(result.get("released"), f"aboutToQuit must close the player and wait until it is released: {result}")

    def test_a_player_that_is_never_closed_does_not_keep_the_process_alive_or_crash_it(self):
        result = self.probe("unclosed")
        self.assertTrue(result.get("picture"), result)

    def test_a_player_that_is_dropped_without_close_does_not_abort_the_process(self):
        result = self.probe("dropped")
        self.assertTrue(result.get("picture"), result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
