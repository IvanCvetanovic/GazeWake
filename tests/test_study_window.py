"""Tests of the study window and its timeline (gazewake_qt/study_window.py, study_timeline.py) and of the --study option of gazewake_qt/__main__.py.

Everything is made up: the study is a hand-made study_model.StudyInfo (days in 2031, participants P01 to P03, no places, no real identifiers), the reading of a folder is a
stand-in function given to the window, the viewer is a stand-in launcher (one test uses the real viewer with a made-up export from tests/synthetic.py). The expected
numbers are worked out by hand from the offsets of the zone (Vienna: UTC+2 in summer, UTC+1 in winter), not taken from the code under test.

Qt runs on the offscreen platform only: no window is ever shown on the real desktop, no real mouse or key input is sent to the system (events are made here and handed to
widgets of this process), no dialog is opened (the folder chooser is replaced), and nothing waits by sleeping (events and threading.Event only).
Run (default Python: the command-line checks run, the Qt tests skip):   python -I -B -X utf8 tests/test_study_window.py
Run (the virtual environment of the desktop app, everything):           <venv>/Scripts/python.exe -I -B -X utf8 tests/test_study_window.py
"""
import ast
import calendar
import contextlib
import copy
import io
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"                      # set outright (not setdefault) before PySide6 is imported: never the real screen

try:
    import PySide6.QtCore  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False
try:
    import av  # noqa: F401
    HAVE_AV = True
except ImportError:
    HAVE_AV = False

from gazewake_qt import __main__ as cli  # noqa: E402
from gazewake_qt.study_model import SOURCES, Finding, ParticipantInfo, SourceInfo, Span, StudyError, StudyInfo, StudySettings  # noqa: E402

SUMMER = "2031-06-03"                                              # a Tuesday; Vienna is two hours ahead of UTC
WINTER = "2031-01-14"                                              # one hour ahead
TZ = "Europe/Vienna"
STATE: dict = {}


def at(day: str, hour: int, minute: int = 0, second: int = 0, *, offset: int = 2) -> int:
    """The instant of a Vienna clock time, with the offset stated by hand."""
    y, m, d = (int(x) for x in day.split("-"))
    return calendar.timegm((y, m, d, hour, minute, second, 0, 0, 0)) - offset * 3600


def source(name: str, status: str = "ok", spans=(), detail: str = "") -> SourceInfo:
    return SourceInfo(name, status, [], list(spans), detail)


def participant_one(folder: str) -> ParticipantInfo:
    """A walk 09:45 to 09:59; the eye recording around it; the wristband two hours early (a suggestion of +2 h); an air file for the whole day."""
    walk = Span(at(SUMMER, 9, 45), at(SUMMER, 9, 59, 1), "walk")
    sources = {
        "eye": source("eye", "ok", [Span(at(SUMMER, 9, 44, 30), at(SUMMER, 10, 1))], "Recorded 09:44 to 10:01 (17 min)."),
        "gps": source("gps", "ok", [Span(walk.start_s, walk.end_s)], "Recorded 09:45 to 09:59 (14 min)."),
        "wrist": source("wrist", "check", [Span(at(SUMMER, 7, 40), at(SUMMER, 8, 5), "worn"), Span(at(SUMMER, 7, 45), at(SUMMER, 7, 59), "data")],
                        "Heart rate 07:45 to 07:59."),
        "air": source("air", "ok", [Span(at(SUMMER, 0, 0), at(SUMMER, 23, 59))], "A file for the whole day."),
        "weather": source("weather", "missing", [], "No weather file."),
    }
    findings = [Finding("note", "RENAMED", "The folder P1 was read as P01.", None),
                Finding("check", "WRIST_LITTLE", "The wristband has little heart rate during the walk. Its clock may be shifted by about 2 hours.", "wrist", 7200),
                Finding("check", "WEATHER_MISSING", "There is no weather file <for> this day.", "weather")]
    return ParticipantInfo("P01", SUMMER, folder, sources, walk, findings, os.path.join(folder, "recording one.zip"), os.path.join(folder, "route one.gpx"))


def participant_two(folder: str) -> ParticipantInfo:
    """No GPS: no walk; only the eye recording."""
    sources = {s: source(s, "missing") for s in SOURCES}
    sources["eye"] = source("eye", "ok", [Span(at(SUMMER, 14, 0), at(SUMMER, 14, 20))], "Recorded 14:00 to 14:20 (20 min).")
    sources["gps"] = source("gps", "problem", [], "The GPS file cannot be read.")
    findings = [Finding("problem", "GPS_MISSING", "The walk cannot be placed without the GPS track.", "gps")]
    return ParticipantInfo("P02", SUMMER, folder, sources, None, findings, os.path.join(folder, "recording two.zip"), None)


def participant_three(folder: str) -> ParticipantInfo:
    """Nothing but a weather file, and a problem with the folder itself (no source)."""
    sources = {s: source(s, "missing") for s in SOURCES}
    sources["weather"] = source("weather", "ok", [Span(at(WINTER, 0, 0, offset=1), at(WINTER, 23, 50, offset=1))])
    findings = [Finding("problem", "TWO_FOLDERS", "Two folders stand for participant 3 on this day.", None)]
    return ParticipantInfo("P03", WINTER, folder, sources, None, findings, None, None)


def made_up_study(root: str, *, database=None) -> StudyInfo:
    folders = [os.path.join(root, name) for name in ("P01", "P02", "P03")]
    people = [participant_one(folders[0]), participant_two(folders[1]), participant_three(folders[2])]
    return StudyInfo(root, os.path.join(root, "data"), StudySettings(local_tz=TZ), people,
                     [Finding("check", "FOLDER_LEFT_OUT", "The folder \"notes\" holds data files but is not a day folder.")], database)


def setUpModule():
    STATE["tmp"] = tempfile.TemporaryDirectory(prefix="gw_study_ui_")
    STATE["dir"] = Path(STATE["tmp"].name)
    STATE["env"] = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(STATE["dir"] / "home"), "GAZEWAKE_QT_SCREEN": "2560x1440"})
    STATE["env"].start()


def tearDownModule():
    STATE["env"].stop()
    STATE["tmp"].cleanup()


_COUNTER = [0]


def fresh(name: str) -> Path:
    _COUNTER[0] += 1
    return STATE["dir"] / f"{_COUNTER[0]:03d}_{name}"


# ------------------------------------------------------------------------------------------------------------------------------ without Qt
class CommandLineChecks(unittest.TestCase):
    """The arguments that cannot go together are refused before anything of Qt is loaded."""

    def refused(self, argv):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
            cli.main(argv)
        self.assertEqual(ctx.exception.code, 2)
        return err.getvalue()

    def test_study_does_not_go_with_a_zip_a_gpx_a_database_or_the_self_test(self):
        for argv, named in ((["--study", "x", "--zip", "a.zip"], "--zip"), (["--study", "x", "--gpx", "a.gpx"], "--gpx"), (["--study", "x", "--db", "a.sqlite"], "--db"),
                            (["--study", "x", "--selftest"], "--selftest"), (["--study", "x", "--zip", "a.zip", "--selftest"], "--zip, --selftest")):
            self.assertIn(f"--study cannot be used together with {named}", self.refused(argv), argv)

    def test_study_needs_a_folder(self):
        self.assertIn("--study", self.refused(["--study"]))
        self.assertIn("--study needs a folder", self.refused(["--study", "  "]))

    def test_the_help_names_the_option(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as ctx:
            cli.main(["--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("--study FOLDER", out.getvalue())

    def test_the_self_test_message_is_the_one_it_was(self):
        self.assertIn("--selftest needs --zip FILE", self.refused(["--selftest"]))


class SourceRules(unittest.TestCase):
    FILES = ("gazewake_qt/study_window.py", "gazewake_qt/study_timeline.py", "gazewake_qt/__main__.py", "tests/test_study_window.py")

    def test_the_files_are_ascii_with_lf_line_ends_and_small(self):
        for rel in self.FILES:
            raw = (ROOT / rel).read_bytes()
            self.assertNotIn(b"\r", raw, rel)
            raw.decode("ascii")
            self.assertLess(len(raw), 200_000, rel)

    def test_the_window_loads_neither_the_scanner_nor_the_viewer_until_they_are_needed(self):
        tree = ast.parse((ROOT / "gazewake_qt" / "study_window.py").read_bytes())
        top = []
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                top += [node.module or ""] + [a.name for a in node.names]
            elif isinstance(node, ast.Import):
                top += [a.name for a in node.names]
        self.assertFalse({"study_scan", "study_readers", "study_checks", "window"} & set(top), top)


if HAVE_QT:
    from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QObject, QPoint, QPointF, QSettings, Qt, QTimer, Signal
    from PySide6.QtGui import QAction, QColor, QGuiApplication, QHelpEvent, QKeySequence, QMouseEvent, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QToolTip, QWidget

    from gazewake_qt import appearance, data, screens, theme
    from gazewake_qt import study_timeline as tl
    from gazewake_qt import study_window as sw

    def app() -> QApplication:
        appearance.prepare_offscreen()
        return appearance.make_app(["test"])

    def pump() -> None:
        QCoreApplication.processEvents()

    def returns(info, calls=None):
        """A stand-in for study_scan.scan_study that gives `info` at once."""
        def scan(folder, progress=None, cancelled=None):
            if calls is not None:
                calls.append(folder)
            progress(0.5, "Reading P01")
            return info
        return scan

    def raises(error):
        def scan(folder, progress=None, cancelled=None):
            raise error
        return scan

    class Stopped(Exception):
        """What the stand-in raises when it was asked to stop (study_scan.StudyCancelled in the program)."""

    class Gate:
        """A reading that waits until the test lets it go on."""

        def __init__(self, info):
            self.info = info
            self.started, self.release = threading.Event(), threading.Event()
            self.saw_cancel = None
            self.thread = None

        def __call__(self, folder, progress=None, cancelled=None):
            self.thread = threading.get_ident()
            progress(0.25, "first file")
            self.started.set()
            if not self.release.wait(30):
                raise AssertionError("the test never let the reading go on")
            self.saw_cancel = cancelled()
            progress(0.75, "after the question")
            if self.saw_cancel:
                raise Stopped()
            return self.info

    class Events(QObject):
        def __init__(self, scanner):
            super().__init__()
            self.got = []
            scanner.progress.connect(self.progress)
            scanner.finished.connect(self.finished)
            scanner.failed.connect(self.failed)

        def progress(self, f, text):
            self.got.append(("progress", f, text, threading.get_ident()))

        def finished(self, info):
            self.got.append(("finished", info, threading.get_ident()))

        def failed(self, message):
            self.got.append(("failed", message, threading.get_ident()))

    class FakeViewer(QWidget):
        """Stands for window.MainWindow: it can refuse to close, and it notes the GPS file it is given."""

        def __init__(self, log, name):
            super().__init__()
            self.log, self.name, self.refuse, self.gpx = log, name, False, []

        def open_gpx(self, path):
            self.gpx.append(path)
            return True

        def closeEvent(self, ev):
            self.log.append(("close asked", self.name))
            if self.refuse:
                ev.ignore()
                return
            self.log.append(("closed", self.name))
            super().closeEvent(ev)

    class FakeLoading(QWidget):
        def __init__(self, owner, log, name):
            super().__init__()
            self.owner, self.log, self.name = owner, log, name
            self.loader = types.SimpleNamespace(is_running=True)

        def closeEvent(self, ev):
            self.log.append(("loading closed", self.name))
            self.owner.abandoned.emit()
            super().closeEvent(ev)

    class StandInLauncher(QObject):
        """Stands for window.Launcher. `finish()` is the end of its loading."""

        ready = Signal(object)
        failed = Signal(str)
        abandoned = Signal()

        def __init__(self, log, number, thememgr, zip_path, **kw):
            super().__init__()
            self.log, self.name = log, f"viewer {number}"
            self.thememgr, self.zip_path, self.kw = thememgr, zip_path, kw
            self.window = None
            self.load_window = FakeLoading(self, log, self.name)
            log.append(("made", self.name))

        def start(self):
            self.log.append(("started", self.name))
            self.load_window.show()

        def finish(self):
            self.window = FakeViewer(self.log, self.name)
            self.window.show()
            self.load_window.hide()
            self.ready.emit(self.window)

    class Factory:
        def __init__(self):
            self.log, self.made = [], []

        def __call__(self, thememgr, zip_path, **kw):
            launcher = StandInLauncher(self.log, len(self.made) + 1, thememgr, zip_path, **kw)
            self.made.append(launcher)
            return launcher

    def send_mouse(widget, kind, x, y, button=Qt.MouseButton.LeftButton):
        """A mouse event made here and handed to `widget` (the pointer of the PC does not move)."""
        pos = QPointF(x, y)
        types_ = {"press": QEvent.Type.MouseButtonPress, "move": QEvent.Type.MouseMove, "release": QEvent.Type.MouseButtonRelease}
        pressed = Qt.MouseButton.NoButton if kind == "release" else button
        ev = QMouseEvent(types_[kind], pos, QPointF(x, y), Qt.MouseButton.NoButton if kind == "move" else button, pressed, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, ev)

    def send_wheel(widget, x, y, dy=120, dx=0, mods=Qt.KeyboardModifier.NoModifier):
        ev = QWheelEvent(QPointF(x, y), QPointF(x, y), QPoint(0, 0), QPoint(dx, dy), Qt.MouseButton.NoButton, mods, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(widget, ev)

    class QtCase(unittest.TestCase):
        @classmethod
        def setUpClass(cls):
            cls.app = app()
            if QGuiApplication.platformName() != "offscreen":
                raise AssertionError("these tests run on the offscreen platform only")

        def setUp(self):
            self.app.setQuitOnLastWindowClosed(False)
            self.themes = appearance.ThemeManager(self.app, "light")
            self.keep = []
            self.addCleanup(self.tidy)

        def tidy(self):
            for w in self.keep:
                if isinstance(w, sw.StudyWindow):
                    if w.scanner is not None:
                        w.scanner.cancel()
                    if w.launcher is not None and getattr(w.launcher, "window", None) is not None:
                        w.launcher.window.refuse = False
                    w.close_viewer()
                w.close()
                w.deleteLater()
            self.keep.clear()
            pump()
            self.app.setStyleSheet("")
            theme.set_current(theme.LIGHT)

        def settle(self, window):
            """Wait for the reading that runs (on its worker thread) and deliver what it sent."""
            scanner = window.scanner
            if scanner is not None:
                self.assertTrue(scanner.wait(30), "the worker ended")
            pump()

        def window(self, info=None, *, scan=None, folder="x", settings=None, factory=None, size=(1280, 700), **kw):
            if info is None:
                info = made_up_study(str(fresh("study")))
            if scan is None:
                scan = returns(info)
            if folder == "x":
                folder = info.root
            self.factory = factory if factory is not None else Factory()
            w = sw.StudyWindow(self.themes, settings_path=settings, folder=folder, scan=scan, launcher_factory=self.factory,
                               choose_folder=kw.pop("choose_folder", lambda parent, start: ""), **kw)
            self.keep.append(w)
            w.resize(*size)
            w.show()
            pump()
            self.settle(w)
            return w

        def select(self, w, row):
            w.list.setCurrentItem(w.list.topLevelItem(row))
            pump()

    # -------------------------------------------------------------------------------------------------------------------------- the timeline's numbers
    class ClockAndTicks(QtCase):
        def test_clock_times_follow_the_zone_summer_and_winter(self):
            clock = tl.LocalClock(TZ)
            if clock.fallback:
                self.skipTest("this PC has no time zone rules")
            self.assertEqual(clock.hhmm(at(SUMMER, 9, 45)), "09:45")
            self.assertEqual(clock.hhmm(at(WINTER, 9, 45, offset=1)), "09:45")
            self.assertEqual(clock.full_day(at(SUMMER, 9, 45)), "3 Jun 2031")
            self.assertEqual(clock.range_text(at(SUMMER, 9, 45), at(SUMMER, 9, 59, 1)), "09:45 to 09:59")
            self.assertEqual(clock.range_text(at(SUMMER, 23, 50), at(SUMMER, 23, 50) + 1200), "3 Jun 23:50 to 4 Jun 00:10")

        def test_a_zone_that_cannot_be_used_gives_utc_and_says_so(self):
            clock = tl.LocalClock("Nowhere/Atlantis")
            self.assertTrue(clock.fallback)
            self.assertEqual((clock.zone, clock.hhmm(at(SUMMER, 9, 45))), ("UTC", "07:45"))

        def test_the_whole_day_has_23_24_or_25_hours(self):
            clock = tl.LocalClock(TZ)
            if clock.fallback:
                self.skipTest("this PC has no time zone rules")
            self.assertEqual(tl.day_range(clock, SUMMER), (at(SUMMER, 0), at(SUMMER, 0) + 86400))
            spring, autumn = "2031-03-30", "2031-10-26"                    # the last Sundays of March and October 2031
            self.assertEqual(tl.day_range(clock, spring), (at(spring, 0, offset=1), at(spring, 0, offset=1) + 23 * 3600))
            self.assertEqual(tl.day_range(clock, autumn), (at(autumn, 0, offset=2), at(autumn, 0, offset=2) + 25 * 3600))
            self.assertIsNone(tl.day_range(clock, "not a day"))

        def test_ticks_are_round_local_times_also_across_the_change_of_the_clocks(self):
            clock = tl.LocalClock(TZ)
            if clock.fallback:
                self.skipTest("this PC has no time zone rules")
            got = tl.tick_times(clock, at(SUMMER, 9, 40), at(SUMMER, 10, 4), 300)
            self.assertEqual(got, [at(SUMMER, 9, m) for m in (40, 45, 50, 55)] + [at(SUMMER, 10, 0)])
            autumn = "2031-10-26"
            got = tl.tick_times(clock, at(autumn, 0, offset=2), at(autumn, 4, offset=1), 3600)
            self.assertEqual([clock.hhmm(t) for t in got], ["00:00", "01:00", "02:00", "02:00", "03:00", "04:00"])
            self.assertEqual([b - a for a, b in zip(got, got[1:])], [3600] * 5)
            spring = "2031-03-30"
            got = tl.tick_times(clock, at(spring, 0, offset=1), at(spring, 4, offset=2), 3600)
            self.assertEqual([clock.hhmm(t) for t in got], ["00:00", "01:00", "03:00", "04:00"])
            self.assertEqual(tl.tick_times(clock, at(SUMMER, 9, 41), at(SUMMER, 9, 44), 300), [])

        def test_a_window_of_years_has_few_ticks_and_comes_back_at_once(self):
            clock = tl.LocalClock(TZ)
            span = 61 * 365 * 86400
            step = tl.tick_step(span, 12)
            self.assertLessEqual(len(tl.tick_times(clock, 0, span, step)), 14)

        def test_steps_and_words(self):
            self.assertEqual(tl.tick_step(24 * 60, 12), 120)
            self.assertEqual(tl.tick_step(86400, 12), 7200)
            self.assertEqual(tl.tick_step(60, 100), 60)
            self.assertEqual([tl.shift_text(s) for s in (7200, -3600, 5400, -45, 0)], ["+2 h", "-1 h", "+1 h 30 min", "-45 s", "+0 s"])
            self.assertEqual([tl.duration_text(s) for s in (30, 840, 3600, 5400)], ["30 s", "14 min", "1 h", "1 h 30 min"])
            self.assertEqual((tl.day_text(SUMMER), tl.day_text("260")), ("3 Jun 2031", "260"))

    class DefaultView(QtCase):
        def test_the_walk_then_the_eye_recording_then_all_data_then_the_day(self):
            p = participant_one("p")
            self.assertEqual(tl.default_view(p, 300), (p.walk.start_s - 300, p.walk.end_s + 300))
            p.walk = None
            self.assertEqual(tl.default_view(p, 300), (at(SUMMER, 9, 44, 30) - 300, at(SUMMER, 10, 1) + 300))
            p.sources["eye"].spans = []
            self.assertEqual(tl.default_view(p, 0), (at(SUMMER, 0), at(SUMMER, 23, 59)))
            for s in p.sources.values():
                s.spans = []
            self.assertEqual(tl.default_view(p, 300, (100, 86500)), (100.0, 86500.0))
            self.assertIsNone(tl.default_view(p, 300, None))
            p.walk = Span(1000, 1001, "walk")
            self.assertEqual(tl.default_view(p, 0), (970.5, 1030.5), "never shorter than a minute")

        def test_ghosts_are_shifted_copies_each_once_and_the_data_stay(self):
            p = participant_one("p")
            p.findings.append(Finding("check", "WRIST_AGAIN", "again", "wrist", 7200))
            p.findings.append(Finding("check", "NOTHING", "no data of that source", "weather", 3600))
            before = copy.deepcopy(p)
            got = tl.ghost_spans(p)
            self.assertEqual([(s, shift) for s, shift, _spans in got], [("wrist", 7200)])
            self.assertEqual([(x.start_s, x.end_s, x.kind) for x in got[0][2]],
                             [(at(SUMMER, 9, 40), at(SUMMER, 10, 5), "worn"), (at(SUMMER, 9, 45), at(SUMMER, 9, 59), "data")])
            self.assertEqual(p, before)

    class Geometry(QtCase):
        def timeline(self, p=None, width=1000, height=222):
            t = tl.StudyTimeline(self.themes)
            self.keep.append(t)
            t.resize(width, height)
            t.show()
            pump()
            self.p = p if p is not None else participant_one("p")
            t.set_participant(self.p, StudySettings(local_tz=TZ))
            if t.clock.fallback:
                self.skipTest("this PC has no time zone rules")
            return t

        def test_the_view_starts_at_the_walk_with_five_minutes_around_and_pixels_follow_the_times(self):
            t = self.timeline()
            self.assertEqual(t.view(), (at(SUMMER, 9, 40), at(SUMMER, 10, 4, 1)))
            r = t.plot_rect()
            self.assertAlmostEqual(t.x_of(t.v0), r.left())
            self.assertAlmostEqual(t.x_of(t.v1), r.right())
            self.assertAlmostEqual(t.x_of((t.v0 + t.v1) / 2), r.center().x())
            self.assertAlmostEqual(t.time_at(t.x_of(at(SUMMER, 9, 50))), at(SUMMER, 9, 50), places=3)
            per_second = r.width() / (24 * 60 + 1)
            walk = t.walk_rect()
            self.assertAlmostEqual(walk.left(), r.left() + 300 * per_second, places=4)
            self.assertAlmostEqual(walk.width(), (14 * 60 + 1) * per_second, places=4)
            self.assertEqual((walk.top(), walk.bottom()), (t.lane_rect("eye").top(), t.lane_rect("weather").bottom()), "all lanes are shaded")

        def test_the_lanes_come_in_the_order_of_the_sources_and_fill_the_height(self):
            t = self.timeline()
            tops = [t.lane_rect(s).top() for s in SOURCES]
            self.assertEqual(tops, sorted(tops))
            self.assertEqual(len(set(tops)), 5)
            for s in SOURCES:
                self.assertEqual(t.lane_at(t.lane_rect(s).center().y()), s)
            self.assertIsNone(t.lane_at(5))
            self.assertLessEqual(t.lane_rect("weather").bottom(), t.height())

        def test_stretches_are_where_their_times_say(self):
            t = self.timeline()
            (span, q), = t.span_rects("eye")
            self.assertAlmostEqual(q.left(), t.x_of(at(SUMMER, 9, 44, 30)))
            self.assertAlmostEqual(q.right(), t.x_of(at(SUMMER, 10, 1)))
            self.assertTrue(t.lane_rect("eye").contains(q))
            (_s, air), = t.span_rects("air")
            self.assertEqual((air.left(), air.right()), (t.plot_rect().left(), t.plot_rect().right()), "a day file is cut to the view")
            self.assertEqual(t.span_rects("wrist"), [], "two hours early: not in the view")
            self.assertEqual(t.span_rects("weather"), [])
            t.set_view(at(SUMMER, 7, 30), at(SUMMER, 8, 30))
            rects = {s.kind: q for s, q in t.span_rects("wrist")}
            self.assertGreater(rects["worn"].top(), rects["data"].bottom() - 0.01, "the thin line lies under the bar")
            self.assertLess(rects["worn"].height(), rects["data"].height())
            self.assertAlmostEqual(rects["data"].left(), t.x_of(at(SUMMER, 7, 45)))
            self.assertAlmostEqual(rects["worn"].right(), t.x_of(at(SUMMER, 8, 5)))

        def test_a_very_short_stretch_is_still_two_pixels_wide(self):
            p = participant_one("p")
            p.sources["eye"].spans = [Span(at(SUMMER, 9, 50), at(SUMMER, 9, 50) + 1)]
            t = self.timeline(p)
            t.show_whole_day()
            (_s, q), = t.span_rects("eye")
            self.assertGreaterEqual(q.width(), 2.0)

        def test_the_ruler_has_local_clock_labels_at_their_places(self):
            t = self.timeline()
            ticks = dict((label, when) for when, label in t.ticks())
            self.assertIn("09:50", ticks)
            self.assertEqual(ticks["09:50"], at(SUMMER, 9, 50))
            for label in ticks:
                self.assertRegex(label, r"^\d\d:\d\d$")
            t.show_whole_day()
            self.assertIn("12:00", [label for _w, label in t.ticks()])

        def test_the_picture_shades_the_walk(self):
            p = participant_one("p")
            t = self.timeline(p)
            image = t.grab().toImage()
            y = int(t.lane_rect("weather").bottom() - 3)                  # a lane without data
            inside, outside = t.walk_rect().left() + 31.0, t.walk_rect().left() - 31.0
            self.assertNotEqual(image.pixelColor(int(inside), y).name(), image.pixelColor(int(outside), y).name())

        def test_the_picture_changes_with_the_theme(self):
            t = self.timeline()
            def background():                                                # beside the date in the corner (the outermost pixels belong to the focus frame)
                return t.grab().toImage().pixelColor(5, 20).name()
            self.assertEqual(background(), theme.LIGHT.panel)
            self.themes.set_choice("dark")
            pump()
            self.assertEqual(background(), theme.DARK.panel)

        def test_the_whole_day_and_the_walk(self):
            t = self.timeline()
            t.show_whole_day()
            self.assertEqual(t.view(), (at(SUMMER, 0), at(SUMMER, 0) + 86400))
            t.show_walk()
            self.assertEqual(t.view(), (at(SUMMER, 9, 40), at(SUMMER, 10, 4, 1)))

        def test_without_a_walk_the_eye_recording_is_shown_and_there_is_no_shading(self):
            t = self.timeline(participant_two("p"))
            self.assertFalse(t.has_walk())
            self.assertIsNone(t.walk_rect())
            self.assertEqual(t.view(), (at(SUMMER, 13, 55), at(SUMMER, 14, 25)))
            t.show_walk()
            self.assertEqual(t.view(), (at(SUMMER, 13, 55), at(SUMMER, 14, 25)))

        def test_nobody_selected(self):
            t = self.timeline()
            t.set_participant(None)
            self.assertEqual((t.span_rects("eye"), t.walk_rect(), t.lane_notes(), t.hover_text(400, 60)), ([], None, [], ""))
            self.assertFalse(t.grab().isNull())

        def test_zoom_keeps_the_instant_under_the_pointer_and_has_limits(self):
            t = self.timeline()
            x = t.plot_rect().left() + t.plot_rect().width() * 0.25
            before = t.time_at(x)
            span = t.v1 - t.v0
            send_wheel(t, x, 80, 120)
            self.assertAlmostEqual(t.v1 - t.v0, span * 0.8, places=3)
            self.assertAlmostEqual(t.time_at(x), before, places=3)
            send_wheel(t, x, 80, -120)
            self.assertAlmostEqual(t.v1 - t.v0, span, places=3)
            for _ in range(60):
                send_wheel(t, x, 80, 120)
            self.assertAlmostEqual(t.v1 - t.v0, tl.MIN_VIEW_S, places=3)
            for _ in range(80):
                send_wheel(t, x, 80, -120)
            self.assertAlmostEqual(t.v1 - t.v0, t.hi - t.lo, places=3)
            self.assertLessEqual(t.lo, at(SUMMER, 0))
            self.assertGreaterEqual(t.hi, at(SUMMER, 0) + 86400)

        def test_panning_by_drag_wheel_and_keys_stays_inside_the_data(self):
            t = self.timeline()
            v0, v1 = t.view()
            y = t.lane_rect("gps").center().y()
            send_mouse(t, "press", 500, y)
            send_mouse(t, "move", 500 + t.plot_rect().width() / 4, y)
            send_mouse(t, "release", 500 + t.plot_rect().width() / 4, y)
            self.assertAlmostEqual(t.v0, v0 - (v1 - v0) / 4, places=3)
            self.assertAlmostEqual(t.v1 - t.v0, v1 - v0, places=3)
            send_mouse(t, "move", 100, y)
            self.assertAlmostEqual(t.v0, v0 - (v1 - v0) / 4, places=3, msg="after the release a move pans no more")
            t.show_walk()
            send_wheel(t, 500, y, 120, mods=Qt.KeyboardModifier.ShiftModifier)
            self.assertAlmostEqual(t.v0, v0 - (v1 - v0) * 0.1, places=3)
            t.show_walk()
            t.pan(-10 ** 8)
            self.assertAlmostEqual(t.v0, t.lo)
            t.pan(10 ** 8)
            self.assertAlmostEqual(t.v1, t.hi)

        def test_the_keys(self):
            t = self.timeline()
            t.setFocus()
            v0, v1 = t.view()
            span = v1 - v0
            QTest.keyClick(t, Qt.Key.Key_Right)
            self.assertAlmostEqual(t.v0, v0 + span * 0.1, places=3)
            QTest.keyClick(t, Qt.Key.Key_Left)
            self.assertAlmostEqual(t.v0, v0, places=3)
            QTest.keyClick(t, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
            self.assertAlmostEqual(t.v0, v0 - span * 0.5, places=3)
            t.show_walk()
            QTest.keyClick(t, Qt.Key.Key_Plus)
            self.assertAlmostEqual(t.v1 - t.v0, span * 0.8, places=3)
            QTest.keyClick(t, Qt.Key.Key_Minus)
            self.assertAlmostEqual(t.v1 - t.v0, span, places=3)
            QTest.keyClick(t, Qt.Key.Key_Home)
            self.assertEqual(t.view(), (at(SUMMER, 0), at(SUMMER, 0) + 86400))
            QTest.keyClick(t, Qt.Key.Key_W)
            self.assertEqual(t.view(), (v0, v1))
            self.assertEqual(t.focusPolicy(), Qt.FocusPolicy.StrongFocus)

        def test_the_suggestion_is_a_striped_ghost_with_words_and_changes_nothing(self):
            p = participant_one("p")
            before = copy.deepcopy(p)
            t = self.timeline(p)
            ghosts = {s.kind: q for _shift, s, q in t.ghost_rects("wrist")}
            self.assertAlmostEqual(ghosts["data"].left(), t.x_of(at(SUMMER, 9, 45)))
            self.assertAlmostEqual(ghosts["data"].right(), t.x_of(at(SUMMER, 9, 59)))
            self.assertAlmostEqual(ghosts["worn"].left(), t.x_of(at(SUMMER, 9, 40)))
            (name, shift, text, box), = t.ghost_labels()
            self.assertEqual((name, shift, text), ("wrist", 7200, "if shifted by +2 h"))
            self.assertFalse(box.intersects(ghosts["data"]), "the words stand beside the stripes when there is room")
            self.assertTrue(t.lane_rect("wrist").contains(box), box)
            image = t.grab().toImage()
            lane = t.lane_rect("wrist")
            row = int(ghosts["data"].center().y())
            colours = {image.pixelColor(x, row).name() for x in range(int(ghosts["data"].left()) + 3, int(ghosts["data"].left()) + 23)
                       if not box.contains(QPointF(x, row))}
            self.assertGreater(len(colours), 1, "stripes: more than one colour along the bar")
            self.assertTrue(lane.contains(ghosts["data"]))
            self.assertEqual(p, before)

        def test_a_lane_with_nothing_in_view_says_why_without_covering_the_ghost(self):
            t = self.timeline()
            notes = {s: (text, box) for s, text, box in t.lane_notes()}
            self.assertEqual(set(notes), {"wrist", "weather"})
            self.assertEqual(notes["weather"][0], "not found")
            self.assertEqual(notes["wrist"][0], "< recorded 07:40 to 08:05")
            self.assertTrue(t.lane_rect("wrist").contains(notes["wrist"][1]))
            for _shift, _s, q in t.ghost_rects("wrist"):
                self.assertFalse(notes["wrist"][1].intersects(q))
            self.assertFalse(notes["wrist"][1].intersects(t.ghost_labels()[0][3]))
            t.set_view(at(SUMMER, 9, 45), at(SUMMER, 9, 59))                 # the stripes fill the lane: the words on them say where the data are
            (_source, _shift, text, box), = t.ghost_labels()
            self.assertEqual(text, "if shifted by +2 h (recorded 07:40 to 08:05)")
            self.assertTrue(t.lane_rect("wrist").contains(box))
            self.assertNotIn("wrist", [s for s, _text, _box in t.lane_notes()], "said once")
            p = participant_one("p")
            p.findings = []
            t.set_participant(p, StudySettings(local_tz=TZ))
            self.assertEqual([(s, words) for s, words, _box in t.lane_notes()], [("wrist", "< recorded 07:40 to 08:05"), ("weather", "not found")])
            t2 = self.timeline(participant_two("p"))
            self.assertIn(("gps", "cannot be shown (see the list below)"), [(s, text) for s, text, _b in t2.lane_notes()])
            t.set_participant(participant_one("p"), StudySettings(local_tz=TZ))
            t.set_view(at(SUMMER, 5), at(SUMMER, 5, 30))
            notes = {s: text for s, text, _b in t.lane_notes()}
            self.assertEqual(notes["eye"], "recorded 09:44 to 10:01 >")
            self.assertEqual(notes["gps"], "recorded 09:45 to 09:59 >")

        def test_hover_says_the_source_and_its_local_start_and_end(self):
            t = self.timeline()

            def over(source_name, when, dy=0.0):
                lane = t.lane_rect(source_name)
                return t.hover_text(t.x_of(when), lane.center().y() + dy)

            self.assertEqual(over("eye", at(SUMMER, 9, 50)), "Eye tracker: 09:44 to 10:01 (17 min)")
            self.assertIn("Walk (from the phone GPS): 09:45 to 09:59", over("weather", at(SUMMER, 9, 50)))
            self.assertIn("Weather station: no data at 09:50", over("weather", at(SUMMER, 9, 50)))
            self.assertEqual(over("weather", at(SUMMER, 9, 42)), "Weather station: no data at 09:42")
            ghost = over("wrist", at(SUMMER, 9, 47), -3)
            self.assertIn("Wristband if shifted by +2 h: 09:45 to 09:59", ghost)
            self.assertIn("nothing is changed", ghost)
            label = t.ghost_labels()[0][3]
            self.assertIn("if shifted by +2 h", t.hover_text(label.center().x(), label.center().y()))
            self.assertEqual(t.hover_text(12, t.lane_rect("eye").center().y()), "Eye tracker\nRecorded 09:44 to 10:01 (17 min).")
            self.assertEqual(t.hover_text(500, 4), "")
            t.set_view(at(SUMMER, 7, 30), at(SUMMER, 8, 30))
            self.assertEqual(over("wrist", at(SUMMER, 7, 50), -3), "Wristband (heart rate): 07:45 to 07:59 (14 min)")
            lane = t.lane_rect("wrist")
            self.assertEqual(t.hover_text(t.x_of(at(SUMMER, 7, 50)), lane.bottom() - 7), "Wristband (on the wrist): 07:40 to 08:05 (25 min)")

        def test_a_tool_tip_is_shown_as_plain_text(self):
            t = self.timeline()
            x, y = int(t.x_of(at(SUMMER, 9, 50))), int(t.lane_rect("eye").center().y())
            QApplication.sendEvent(t, QHelpEvent(QEvent.Type.ToolTip, QPoint(x, y), t.mapToGlobal(QPoint(x, y))))
            self.assertIn("Eye tracker: 09:44 to 10:01", QToolTip.text())
            QToolTip.hideText()

        def test_the_summary_in_words_names_every_source(self):
            t = self.timeline()
            text = t.accessibleDescription()
            for part in ("Walk: 09:45 to 09:59.", "Eye tracker: 09:44 to 10:01.", "Weather station: nothing to show.", "Wristband if shifted by +2 h"):
                self.assertIn(part, text)

        def test_it_fits_a_narrow_window(self):
            t = self.timeline(width=420, height=170)
            self.assertLessEqual(t.minimumSizeHint().width(), 420)
            self.assertGreater(t.plot_rect().width(), 200)
            self.assertFalse(t.grab().isNull())

    # -------------------------------------------------------------------------------------------------------------------------- found by the review
    class Reviewed(QtCase):
        def timeline(self, p, width=1000, height=222):
            t = tl.StudyTimeline(self.themes)
            self.keep.append(t)
            t.resize(width, height)
            t.show()
            pump()
            t.set_participant(p, StudySettings(local_tz=TZ))
            if t.clock.fallback:
                self.skipTest("this PC has no time zone rules")
            return t

        def test_a_suggestion_that_lies_outside_the_view_is_named_at_the_edge_beyond_which_it_lies(self):
            for shift, words, times in ((7200, "if shifted by +2 h", "11:45 to 11:59"), (-7200, "if shifted by -2 h", "07:45 to 07:59")):
                p = participant_one("p")
                p.findings = [Finding("check", "GPS_SHIFT", "The GPS track may be shifted.", "gps", shift)]
                t = self.timeline(p)
                self.assertEqual(t.ghost_rects("gps"), [], "the moved track is not in the view of the walk")
                (name, got, text, box), = t.ghost_labels()
                self.assertEqual((name, got), ("gps", shift))
                lane = t.lane_rect("gps")
                self.assertTrue(lane.contains(box), box)
                if shift > 0:
                    self.assertTrue(text.startswith(words) and text.endswith(" >"), text)
                    self.assertAlmostEqual(box.right(), lane.right() - 2.0)
                else:
                    self.assertTrue(text.startswith("< " + words), text)
                    self.assertAlmostEqual(box.left(), lane.left() + 2.0)
                (_span, bar), = t.span_rects("gps")
                self.assertFalse(box.intersects(bar), "the words leave the data in view free")
                self.assertIn(f"Phone GPS {words}: {times}", t.hover_text(box.center().x(), box.center().y()))
                t.show_whole_day()
                self.assertEqual([x[2] for x in t.ghost_labels()], [words], "in view again: the words stand at the stripes")
            p = participant_one("p")                                          # neither the data nor the stripes in view: the note about the data says enough
            t = self.timeline(p)
            t.set_view(at(SUMMER, 5), at(SUMMER, 5, 30))
            self.assertEqual(t.ghost_labels(), [])

        def test_stripes_show_also_where_they_lie_on_the_sources_own_bar(self):
            p = participant_one("p")
            p.findings = [Finding("check", "AIR_CLOCK", "The air sensor's times may be shifted.", "air", -3600)]
            for name in ("light", "dark"):
                self.themes.set_choice(name)
                pump()
                t = self.timeline(p)
                (_shift, _span, ghost), = t.ghost_rects("air")
                (_s, bar), = t.span_rects("air")
                self.assertEqual((ghost.left(), ghost.right()), (bar.left(), bar.right()), "a day file: the stripes lie on the bar all along")
                label = t.ghost_labels()[0][3]
                image = t.grab().toImage()
                row = int(ghost.center().y())
                colours = {image.pixelColor(x, row).name() for x in range(int(label.right()) + 5, int(label.right()) + 45)}
                self.assertGreater(len(colours), 1, f"stripes in the {name} theme")

        def test_the_corner_names_the_day_that_is_looked_at_not_the_one_the_margin_reaches_into(self):
            p = participant_one("p")
            p.walk, p.findings = None, []
            p.sources = {s: source(s, "missing") for s in SOURCES}
            p.sources["weather"] = source("weather", "ok", [Span(at(SUMMER, 0), at(SUMMER, 0) + 86400)])
            t = self.timeline(p)
            self.assertLess(t.v0, at(SUMMER, 0), "the margin reaches into the day before")
            self.assertEqual(t.corner_text(), "3 Jun 2031")
            t.show_whole_day()
            self.assertEqual(t.corner_text(), "3 Jun 2031")
            t.set_view(at(SUMMER, 0) - 900, at(SUMMER, 0) + 900)              # across midnight: the ruler names the new day at 00:00, the corner the earlier one
            self.assertEqual(t.corner_text(), "2 Jun 2031")

        def test_a_view_of_many_years_names_the_years(self):
            p = participant_one("p")
            p.walk = Span(0, at(SUMMER, 10), "walk")                          # one track point without a clock: 1 January 1970
            t = self.timeline(p)
            self.assertEqual(t.clock.range_text(0, at(SUMMER, 10)), "1 Jan 1970 01:00 to 3 Jun 2031 10:00")
            labels = [label for _when, label in t.ticks()]
            self.assertTrue(labels)
            for label in labels:
                self.assertRegex(label, r"^[A-Z][a-z]{2} \d{4}$")
            self.assertEqual(t.corner_text(), "1970 to 2031")
            self.assertFalse(t.grab().isNull())

        def test_a_tall_window_gives_the_height_to_the_list_not_to_an_empty_strip_under_the_lanes(self):
            w = self.window(size=(1920, 1040))
            t = w.timeline
            self.assertLessEqual(t.height() - t.lane_rect("weather").bottom(), tl.BOTTOM_PAD + 0.5)
            self.assertGreater(w.findings.height(), t.height())

        def test_a_long_folder_path_is_cut_in_the_middle_so_that_the_study_name_stays_readable(self):
            root = str(fresh("a_long_folder_name_" * 5) / "Walk study 2031")
            w = self.window(made_up_study(root), size=(890, 430))
            self.assertEqual(w.folder_label.text(), os.path.abspath(root))
            shown = w.folder_label.shown_text()
            self.assertNotEqual(shown, w.folder_label.text())
            self.assertTrue(shown.endswith("Walk study 2031"), shown)
            self.assertTrue(shown.startswith(os.path.abspath(root)[:3]), shown)
            self.assertFalse(w.folder_label.grab().isNull())

    # -------------------------------------------------------------------------------------------------------------------------- the reading on its thread
    class Scanning(QtCase):
        def test_progress_and_result_arrive_in_the_thread_of_the_screen(self):
            info = made_up_study(str(fresh("s")))
            workers = []

            def scan(folder, progress=None, cancelled=None):
                workers.append((folder, threading.get_ident(), cancelled()))
                progress(0.5, "half")
                return info
            scanner = sw.StudyScanner("folder", scan=scan)
            events = Events(scanner)
            scanner.start()
            self.assertTrue(scanner.wait(30))
            self.assertEqual(events.got, [], "nothing is delivered before the screen's thread runs its events")
            pump()
            here = threading.get_ident()
            self.assertEqual([e[0] for e in events.got], ["progress", "finished"])
            self.assertEqual({e[-1] for e in events.got}, {here})
            self.assertIs(events.got[1][1], info)
            self.assertEqual((workers[0][0], workers[0][2]), ("folder", False))
            self.assertNotEqual(workers[0][1], here)
            self.assertFalse(scanner.is_running)
            self.assertRaises(RuntimeError, scanner.start)

        def test_after_cancel_nothing_arrives_not_even_what_was_sent_before(self):
            gate = Gate(made_up_study("r"))
            scanner = sw.StudyScanner("folder", scan=gate)
            events = Events(scanner)
            scanner.start()
            self.assertTrue(gate.started.wait(30))
            scanner.cancel()                                                # the first progress report is sent already and not yet delivered
            scanner.cancel()
            self.assertTrue(scanner.is_running, "cancel does not wait")
            gate.release.set()
            self.assertTrue(scanner.wait(30))
            pump()
            self.assertEqual((events.got, gate.saw_cancel), ([], True))

        def test_a_result_that_is_waiting_for_delivery_is_dropped_by_cancel(self):
            scanner = sw.StudyScanner("folder", scan=returns(made_up_study("r")))
            events = Events(scanner)
            scanner.start()
            self.assertTrue(scanner.wait(30))
            scanner.cancel()
            pump()
            self.assertEqual(events.got, [])

        def test_what_goes_wrong_is_one_plain_sentence(self):
            for error, expected in ((StudyError("No day folder was found."), "No day folder was found."),
                                    (ValueError("secret detail"), "The study folder could not be read because of an unexpected error (ValueError)."),
                                    (MemoryError(), "There is not enough free memory on this PC to read this study folder. Close other programs and try again.")):
                scanner = sw.StudyScanner("folder", scan=raises(error))
                events = Events(scanner)
                scanner.start()
                self.assertTrue(scanner.wait(30))
                pump()
                self.assertEqual([e[:2] for e in events.got], [("failed", expected)])
                if isinstance(error, ValueError):
                    self.assertIn("secret detail", scanner.error_detail)

        def test_without_a_stand_in_the_scanner_of_the_program_is_loaded_on_the_worker_thread(self):
            seen = []
            fake = types.ModuleType("gazewake_qt.study_scan")
            info = made_up_study("r")

            def scan_study(folder, progress=None, cancelled=None):
                seen.append((folder, callable(progress), callable(cancelled)))
                return info
            fake.scan_study = scan_study
            with mock.patch.dict(sys.modules, {"gazewake_qt.study_scan": fake}):
                scanner = sw.StudyScanner("the folder")
                events = Events(scanner)
                scanner.start()
                self.assertTrue(scanner.wait(30))
                pump()
            self.assertEqual(seen, [("the folder", True, True)])
            self.assertEqual([e[0] for e in events.got], ["finished"])

    # -------------------------------------------------------------------------------------------------------------------------- the window
    class WindowList(QtCase):
        def test_every_participant_with_a_mark_for_every_source(self):
            w = self.window()
            self.assertEqual(w.list.topLevelItemCount(), 3)
            self.assertEqual([w.list.headerItem().text(i) for i in range(7)], ["Participant", "Day", "Eye", "GPS", "Wrist", "Air", "Weather"])
            rows = [w.list.topLevelItem(i) for i in range(3)]
            self.assertEqual([(r.text(0), r.text(1)) for r in rows], [("P01", "3 Jun 2031"), ("P02", "3 Jun 2031"), ("P03", "14 Jan 2031")])
            marks = [[r.data(c, sw.STATUS_ROLE) for c in range(2, 7)] for r in rows]
            self.assertEqual(marks, [["ok", "ok", "check", "ok", "missing"], ["ok", "problem", "missing", "missing", "missing"],
                                     ["missing", "missing", "missing", "missing", "ok"]])
            self.assertEqual([r.data(0, sw.STATUS_ROLE) for r in rows], ["check", "problem", "problem"], "the worst of sources and findings")
            tip = rows[0].toolTip(4)
            for part in ("Wristband: please check", "Heart rate 07:45 to 07:59.", "may be shifted by about 2 hours"):
                self.assertIn(part, tip)
            self.assertIn("&lt;for&gt;", rows[0].toolTip(6), "text is shown as text")
            self.assertEqual(rows[1].data(3, Qt.ItemDataRole.AccessibleTextRole), "Phone GPS: problem")

        def test_the_day_is_written_and_the_columns_fill_the_list(self):
            w = self.window()
            self.select(w, 2)
            for choice in ("light", "dark"):
                self.themes.set_choice(choice)
                pump()
                image = w.list.viewport().grab().toImage()
                for row in range(2):
                    for column in (0, 1):
                        r = w.list.visualRect(w.list.indexFromItem(w.list.topLevelItem(row), column))
                        from_x = r.left() + (36 if column == 0 else 0)                 # in the first column: right of the mark, where the number stands
                        colours = {image.pixelColor(x, y).name() for x in range(from_x, r.right()) for y in range(r.top() + 4, r.bottom() - 4)}
                        self.assertGreater(len(colours), 1, (choice, row, column, "no text is drawn"))
            self.assertEqual(sum(w.list.columnWidth(i) for i in range(7)), w.list.viewport().width())

        def test_a_mark_is_never_colour_alone(self):
            self.assertEqual(set(sw.STATUS_SYMBOLS), {"ok", "check", "problem", "missing"})
            self.assertEqual(len(set(sw.STATUS_SYMBOLS.values())), 4)
            self.assertTrue(all(s.strip() for s in sw.STATUS_SYMBOLS.values()))
            w = self.window()
            for status in sw.STATUS_SYMBOLS:
                self.assertIn(f"{sw.STATUS_SYMBOLS[status]} = {sw.STATUS_WORDS[status]}", w.list_legend.text())

        def test_the_marks_are_drawn_in_their_colours_in_both_themes(self):
            w = self.window()
            self.select(w, 2)                                                # the rows that are looked at are not selected
            for choice in ("light", "dark"):
                self.themes.set_choice(choice)
                pump()
                t = theme.current()
                image = w.list.viewport().grab().toImage()
                for row, column, colour in ((1, 3, t.lane_blink), (0, 4, t.lane_saccade), (0, 2, t.lane_fixation)):
                    r = w.list.visualRect(w.list.indexFromItem(w.list.topLevelItem(row), column))
                    want = QColor(colour)
                    near = any(abs(c.red() - want.red()) + abs(c.green() - want.green()) + abs(c.blue() - want.blue()) < 24
                               for x in range(r.left(), r.right()) for c in (image.pixelColor(x, r.center().y()),))
                    self.assertTrue(near, (choice, row, column))

        def test_the_first_participant_is_selected_and_the_right_side_shows_it(self):
            w = self.window()
            self.assertIs(w.stack.currentWidget(), w.splitter)
            self.assertEqual(w.current_participant().pid, "P01")
            self.assertEqual(w.title.text(), "P01 - 3 Jun 2031   (please check)")
            self.assertIs(w.timeline.participant, w.current_participant())
            self.assertEqual(w.timeline.settings.local_tz, TZ)
            self.assertTrue(w.participant_btn.isEnabled() and w.walk_btn.isEnabled() and w.day_btn.isEnabled())
            text = w.findings.toPlainText()
            order = [text.index(part) for part in ("About P01", "[?] Please check. Wristband:", "Weather station: There is no weather file <for> this day.",
                                                   "[i] Note.", "About the whole study", "holds data files but is not a day folder")]
            self.assertEqual(order, sorted(order), text)
            self.assertIn("suggestion only: nothing is changed", text)

        def test_choosing_another_participant(self):
            w = self.window()
            self.select(w, 1)
            self.assertEqual(w.title.text(), "P02 - 3 Jun 2031   (problem)")
            self.assertIs(w.timeline.participant, w.info.participants[1])
            self.assertFalse(w.walk_btn.isEnabled(), "no GPS: no walk to show")
            self.assertIn("[!] Problem. Phone GPS: The walk cannot be placed without the GPS track.", w.findings.toPlainText())
            self.assertNotIn("Wristband:", w.findings.toPlainText())
            self.select(w, 2)
            self.assertFalse(w.participant_btn.isEnabled())
            self.assertIn("no single eye-tracker export", w.participant_btn.toolTip())
            self.assertIn("Two folders stand for participant 3", w.findings.toPlainText())

        def test_the_buttons_of_the_timeline(self):
            w = self.window()
            QTest.mouseClick(w.day_btn, Qt.MouseButton.LeftButton)
            self.assertEqual(w.timeline.view(), (at(SUMMER, 0), at(SUMMER, 0) + 86400))
            QTest.mouseClick(w.walk_btn, Qt.MouseButton.LeftButton)
            self.assertEqual(w.timeline.view(), (at(SUMMER, 9, 40), at(SUMMER, 10, 4, 1)))

        def test_a_study_without_participants_still_says_what_it_found(self):
            info = made_up_study(str(fresh("empty")))
            info.participants = []
            w = self.window(info)
            self.assertEqual(w.title.text(), "No participants were found in this folder.")
            self.assertIn("About the whole study", w.findings.toPlainText())
            self.assertFalse(w.participant_btn.isEnabled() or w.walk_btn.isEnabled() or w.day_btn.isEnabled())
            self.assertFalse(w.open_participant())

        def test_with_no_folder_the_window_says_what_to_do(self):
            w = self.window(folder=None)
            self.assertIs(w.stack.currentWidget(), w.empty)
            self.assertIn("Open study folder...", w.empty.text())
            self.assertIn("Nothing in it is changed", w.empty.text())
            self.assertFalse(w.scan_row.isVisible())
            self.assertFalse(w.open_participant())

        def test_a_change_of_theme_redraws_the_findings(self):
            w = self.window()
            light = w.findings.toHtml()
            self.themes.set_choice("dark")
            pump()
            self.assertNotEqual(w.findings.toHtml(), light)
            self.assertIn(theme.DARK.lane_saccade, w.findings.toHtml())
            self.assertIn(theme.DARK.panel, w.styleSheet())

    class WindowReading(QtCase):
        def test_the_progress_shows_while_the_folder_is_read_and_cancel_stops_it(self):
            info = made_up_study(str(fresh("gate")))
            gate = Gate(info)
            self.factory = Factory()
            w = sw.StudyWindow(self.themes, folder=info.root, scan=gate, launcher_factory=self.factory)
            self.keep.append(w)
            w.show()
            self.assertTrue(gate.started.wait(30))
            pump()
            self.assertTrue(w.is_scanning and w.scan_row.isVisible() and w.cancel_btn.isVisible() and w.cancel_shortcut.isEnabled())
            self.assertIn("Reading the study folder.", w.empty.text())
            self.assertEqual((w.progress.value(), w.progress_label.text()), (250, "first file"))
            self.assertEqual(w.folder_label.text(), os.path.abspath(info.root))
            scanner = w.scanner
            QTest.mouseClick(w.cancel_btn, Qt.MouseButton.LeftButton)
            self.assertFalse(w.is_scanning or w.scan_row.isVisible() or w.cancel_shortcut.isEnabled())
            self.assertIn("cancelled", w.message.text())
            gate.release.set()
            self.assertTrue(scanner.wait(30))
            pump()
            self.assertTrue(gate.saw_cancel)
            self.assertIsNone(w.info, "the result of a cancelled reading is dropped")
            self.assertIs(w.stack.currentWidget(), w.empty)
            self.assertIn("No study is open.", w.empty.text())
            self.assertEqual(w.folder_label.text(), "")

        def test_escape_cancels(self):
            gate = Gate(made_up_study("r"))
            w = sw.StudyWindow(self.themes, folder=str(fresh("esc")), scan=gate)
            self.keep.append(w)
            w.show()
            w.activateWindow()
            self.assertTrue(gate.started.wait(30))
            pump()
            scanner = w.scanner
            QTest.keyClick(w, Qt.Key.Key_Escape)
            pump()
            self.assertTrue(scanner.is_cancelled)
            self.assertFalse(w.is_scanning)
            gate.release.set()
            self.assertTrue(scanner.wait(30))

        def test_a_second_folder_gives_up_the_first_reading(self):
            first, second = made_up_study(str(fresh("one"))), made_up_study(str(fresh("two")))
            gate = Gate(first)

            def scan(folder, progress=None, cancelled=None):
                if folder == os.path.abspath(first.root):
                    return gate(folder, progress=progress, cancelled=cancelled)
                return second
            w = sw.StudyWindow(self.themes, folder=first.root, scan=scan)
            self.keep.append(w)
            self.assertTrue(gate.started.wait(30))
            old = w.scanner
            w.open_folder(second.root)
            self.assertTrue(old.is_cancelled)
            self.settle(w)
            self.assertIs(w.info, second)
            gate.release.set()
            self.assertTrue(old.wait(30))
            pump()
            self.assertIs(w.info, second)

        def test_closing_the_window_stops_the_reading(self):
            gate = Gate(made_up_study("r"))
            w = sw.StudyWindow(self.themes, folder=str(fresh("close")), scan=gate)
            self.keep.append(w)
            w.show()
            self.assertTrue(gate.started.wait(30))
            scanner = w.scanner
            self.assertTrue(w.close())
            self.assertTrue(scanner.is_cancelled)
            gate.release.set()
            self.assertTrue(scanner.wait(30))
            pump()
            self.assertIsNone(w.info)

        def test_a_folder_that_cannot_be_used_is_said_and_the_study_on_screen_stays(self):
            good = made_up_study(str(fresh("good")))
            bad = str(fresh("bad"))

            def scan(folder, progress=None, cancelled=None):
                if folder == os.path.abspath(bad):
                    raise StudyError("No day folder was found here.")
                return good
            w = self.window(good, scan=scan)
            got = []
            w.studyFailed.connect(got.append)
            self.select(w, 1)
            w.open_folder(bad)
            self.settle(w)
            self.assertEqual(got, ["No day folder was found here."])
            for part in ("[!] This folder cannot be used", "No day folder was found here.", "The study shown is the one read before."):
                self.assertIn(part, w.message.text())
            self.assertTrue(w.message.isVisible())
            self.assertIs(w.info, good)
            self.assertEqual((w.folder_label.text(), w.current_participant().pid), (good.root, "P02"))
            self.assertFalse(w.is_scanning)

        def test_reading_again_keeps_the_selected_participant(self):
            info = made_up_study(str(fresh("again")))
            w = self.window(info)
            self.select(w, 2)
            w.open_folder(info.root)
            self.settle(w)
            self.assertEqual(w.current_participant().pid, "P03")

        def test_the_folder_is_remembered_and_opened_at_the_next_start(self):
            ini = fresh("study settings.ini")
            info = made_up_study(str(fresh("Studie \u00dcbung, walk 1")))
            calls = []
            self.window(info, scan=returns(info, calls), settings=ini)
            self.assertEqual(QSettings(str(ini), QSettings.Format.IniFormat).value(sw.SETTINGS_KEY), os.path.abspath(info.root))
            w = self.window(info, scan=returns(info, calls), settings=ini, folder=None)
            self.assertEqual(calls, [os.path.abspath(info.root)] * 2)
            self.assertIs(w.info, info)

        def test_a_folder_given_goes_before_the_remembered_one(self):
            ini = fresh("given.ini")
            one, two = made_up_study(str(fresh("a"))), made_up_study(str(fresh("b")))
            calls = []
            self.window(one, scan=returns(one, calls), settings=ini)
            self.window(two, scan=returns(two, calls), settings=ini)
            self.assertEqual(calls, [os.path.abspath(one.root), os.path.abspath(two.root)])

        def test_a_failed_or_cancelled_reading_is_not_remembered(self):
            ini = fresh("keep.ini")
            good = made_up_study(str(fresh("good")))
            self.window(good, settings=ini)
            self.window(good, scan=raises(StudyError("no")), settings=ini, folder=str(fresh("bad")))
            gate = Gate(good)
            w = sw.StudyWindow(self.themes, settings_path=ini, folder=str(fresh("slow")), scan=gate)
            self.keep.append(w)
            self.assertTrue(gate.started.wait(30))
            scanner = w.scanner
            w.cancel_scan()
            gate.release.set()
            self.assertTrue(scanner.wait(30))
            self.assertEqual(w.saved_folder(), os.path.abspath(good.root))

        def test_without_a_settings_file_nothing_is_remembered(self):
            w = self.window()
            self.assertEqual(w.saved_folder(), "")

        def test_the_folder_dialog_is_asked_and_a_closed_one_does_nothing(self):
            info = made_up_study(str(fresh("dialog")))
            answers, asked, calls = ["", info.root], [], []

            def choose(parent, start):
                asked.append((parent, start))
                return answers.pop(0)
            w = self.window(info, scan=returns(info, calls), folder=None, choose_folder=choose)
            QTest.mouseClick(w.open_btn, Qt.MouseButton.LeftButton)
            self.assertEqual((calls, w.is_scanning), ([], False))
            QTest.mouseClick(w.open_btn, Qt.MouseButton.LeftButton)
            self.settle(w)
            self.assertEqual(calls, [os.path.abspath(info.root)])
            self.assertIs(w.info, info)
            self.assertEqual([p for p, _s in asked], [w, w])

        def test_the_dialog_of_the_program_is_the_folder_dialog_of_qt(self):
            with mock.patch.object(sw.QFileDialog, "getExistingDirectory", return_value="chosen") as dialog:
                self.assertEqual(sw._ask_for_folder(None, "start"), "chosen")
            self.assertEqual(dialog.call_args.args[2], "start")

    class WindowKeysAndSize(QtCase):
        def focus_is(self, widget):
            self.assertIs(self.app.focusWidget(), widget, f"focus is on {self.app.focusWidget()}")

        def test_arrows_choose_and_enter_opens_once(self):
            w = self.window()
            w.activateWindow()
            w.list.setFocus()
            QTest.keyClick(w.list, Qt.Key.Key_Down)
            pump()
            self.assertEqual(w.current_participant().pid, "P02")
            QTest.keyClick(w.list, Qt.Key.Key_Return)
            self.assertEqual([m.kw["label"] for m in self.factory.made], ["P02 - 3 Jun 2031"])
            QTest.keyClick(w.list, Qt.Key.Key_Up)
            QTest.keyClick(w.list, Qt.Key.Key_Enter)
            self.assertEqual([m.kw["label"] for m in self.factory.made], ["P02 - 3 Jun 2031", "P01 - 3 Jun 2031"])

        def test_a_double_click_opens_once(self):
            w = self.window()
            r = w.list.visualItemRect(w.list.topLevelItem(1))
            where = QPoint(r.left() + 20, r.center().y())
            QTest.mouseClick(w.list.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, where)
            self.assertEqual(self.factory.made, [], "one click only chooses")
            QTest.mouseDClick(w.list.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, where)
            pump()
            self.assertEqual([m.kw["label"] for m in self.factory.made], ["P02 - 3 Jun 2031"])

        def test_enter_presses_the_buttons(self):
            w = self.window()
            w.activateWindow()
            w.participant_btn.setFocus()
            QTest.keyClick(w.participant_btn, Qt.Key.Key_Return)
            self.assertEqual(len(self.factory.made), 1)
            w.day_btn.setFocus()
            QTest.keyClick(w.day_btn, Qt.Key.Key_Enter)
            self.assertEqual(w.timeline.view()[1] - w.timeline.view()[0], 86400)

        def test_tab_goes_through_everything_in_order(self):
            w = self.window()
            w.activateWindow()
            pump()
            w.open_btn.setFocus()
            for widget in (w.list, w.participant_btn, w.walk_btn, w.day_btn, w.timeline, w.findings):
                QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
                self.focus_is(widget)

        def test_control_o_asks_for_a_folder(self):
            asked = []
            w = self.window(choose_folder=lambda parent, start: asked.append(start) or "")
            w.activateWindow()
            pump()
            w.list.setFocus()
            QTest.keyClick(w.list, Qt.Key.Key_O, Qt.KeyboardModifier.ControlModifier)
            pump()
            self.assertEqual(asked, [w.info.root])

        def test_it_fits_a_laptop_screen_of_1366_by_768(self):
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": "1366x768"}):
                w = self.window()
                w.fit_to_screen()
                g = w.geometry()
                self.assertLessEqual((g.width(), g.height()), (1350, 688))
            hint = w.minimumSizeHint()
            self.assertLessEqual(hint.width(), 1000)
            self.assertLessEqual(hint.height(), 640)
            w.resize(1280, 680)
            pump()
            self.assertEqual((w.width(), w.height()), (1280, 680))
            for part in (w.open_btn, w.list, w.participant_btn, w.timeline, w.findings):
                corner = part.mapTo(w, QPoint(part.width(), part.height()))
                self.assertLessEqual((corner.x(), corner.y()), (1280, 680))
            self.assertGreaterEqual(w.list.viewport().width(), w.list.wanted_width() - 20, "no column of the list is cut")
            self.assertGreaterEqual(w.findings.height(), 90)
            for spec in ("1366x768", "1366x768@1.25", "1366x768@1.5"):       # the smallest size with a window frame fits the usable area, also on a scaled screen
                area = screens.parse_screen_spec(spec)[0].available
                self.assertLessEqual(sw.MIN_SIZE[0] + screens.FRAME_FALLBACK.width, area.w, spec)
                self.assertLessEqual(sw.MIN_SIZE[1] + screens.FRAME_FALLBACK.height, area.h, spec)
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": "1366x768@1.5"}):
                w.fit_to_screen()
                pump()
                self.assertLessEqual((w.width(), w.height()), (895, 432))

        def test_at_its_smallest_every_lane_and_every_column_can_be_seen(self):
            w = self.window()
            w.say("Opening P01 - 3 Jun 2031 in the viewer...")
            w.resize(1, 1)                                                   # as small as the window lets itself be made
            pump()
            pump()                                                           # (the layout follows what the resize changed)
            self.assertEqual((w.width(), w.height()), sw.MIN_SIZE)
            self.assertLessEqual(w.minimumSizeHint().width(), sw.MIN_SIZE[0])
            self.assertLessEqual(w.minimumSizeHint().height(), sw.MIN_SIZE[1])
            self.assertGreaterEqual(w.timeline.height(), w.timeline.minimumSizeHint().height())
            self.assertLessEqual(w.timeline.lane_rect("weather").bottom(), w.timeline.height())
            self.assertGreaterEqual(w.list.viewport().width(), w.list.wanted_width() - 20)
            for part in (w.participant_btn, w.timeline, w.findings, w.list):
                corner = part.mapTo(w, QPoint(part.width(), part.height()))
                self.assertLessEqual(corner.x(), w.width(), part)
                self.assertLessEqual(corner.y(), w.height(), part)

        def test_in_a_short_window_nothing_is_drawn_over_anything_else(self):
            w = self.window()
            long_news = "[!] This folder cannot be used: " + "a long folder name " * 8 + "\nNo day folder was found.\nThe study shown is the one read before."
            for size in (sw.MIN_SIZE, (895, 432), (1280, 688)):
                for news in ("", "Opening P01 - 3 Jun 2031 in the viewer...", long_news):
                    w.say(news)
                    w.resize(*size)
                    pump()
                    pump()
                    stack = [w.participant_btn, w.walk_btn, w.timeline] + ([w.timeline_legend] if w.timeline_legend.isVisible() else []) + [w.findings]
                    for above, below in zip(stack, stack[1:]):
                        self.assertLessEqual(above.mapTo(w, QPoint(0, above.height())).y(), below.mapTo(w, QPoint(0, 0)).y(), (size, news[:20], above, below))
                    self.assertGreaterEqual(w.timeline.height(), w.timeline.minimumSizeHint().height(), (size, news[:20]))
            w.say("")
            w.resize(*sw.MIN_SIZE)
            pump()
            self.assertTrue(w.timeline_legend.isVisible(), "the explanation is there when there is room, also in the smallest window")

    # -------------------------------------------------------------------------------------------------------------------------- the viewer
    class Viewer(QtCase):
        def test_the_launcher_is_given_the_participant(self):
            ini = fresh("viewer.ini")
            info = made_up_study(str(fresh("v")), database=str(fresh("urban.sqlite")))
            w = self.window(info, settings=ini)
            self.assertTrue(w.open_participant())
            launcher, = self.factory.made
            p = info.participants[0]
            self.assertIs(launcher.thememgr, self.themes)
            self.assertEqual(launcher.zip_path, p.zip_path)
            zone, note = data.resolve_time_zone(TZ)
            expected = {"settings_path": ini, "player_kind": "auto", "marks_dir": None, "label": "P01 - 3 Jun 2031", "db_path": info.database_path, "tz": zone}
            if note:
                expected["tz_note"] = note
            self.assertEqual(launcher.kw, expected)
            self.assertEqual(self.factory.log, [("made", "viewer 1"), ("started", "viewer 1")])
            self.assertIn("Opening P01 - 3 Jun 2031", w.message.text())
            self.assertIs(w.launcher, launcher, "the window keeps it")
            launcher.finish()
            self.assertEqual(launcher.window.gpx, [p.gpx_path])
            self.assertIn("is open in the viewer window", w.message.text())

        def test_without_a_database_of_the_study_the_one_near_the_recording_is_used_and_no_gps_file_is_opened(self):
            w = self.window()
            self.select(w, 1)
            with mock.patch.object(data, "find_database", return_value="near.sqlite") as find:
                self.assertTrue(w.open_participant())
            launcher, = self.factory.made
            find.assert_called_once_with(w.info.participants[1].zip_path)
            self.assertEqual(launcher.kw["db_path"], "near.sqlite")
            launcher.finish()
            self.assertEqual(launcher.window.gpx, [])

        def test_the_player_and_the_folder_of_the_marks_of_the_command_line_are_passed_on(self):
            w = self.window(player_kind="pyav", annotations_dir="marks folder")
            w.open_participant()
            kw = self.factory.made[0].kw
            self.assertEqual((kw["player_kind"], kw["marks_dir"], kw["annotations_dir"]), ("pyav", "marks folder", "marks folder"))

        def test_a_pc_without_zone_rules_opens_in_utc_and_says_so(self):
            w = self.window()
            with mock.patch.object(data, "resolve_time_zone", return_value=("UTC", "times are UTC")) as resolve:
                w.open_participant()
            resolve.assert_called_once_with(TZ)
            self.assertEqual((self.factory.made[0].kw["tz"], self.factory.made[0].kw["tz_note"]), ("UTC", "times are UTC"))

        def test_a_zone_that_is_not_known_is_said_and_nothing_opens(self):
            w = self.window()
            with mock.patch.object(data, "resolve_time_zone", side_effect=data.TimeZoneProblem("The zone is not known.")):
                self.assertFalse(w.open_participant())
            self.assertEqual(self.factory.made, [])
            self.assertIn("The zone is not known.", w.message.text())

        def test_the_earlier_viewer_is_closed_first(self):
            w = self.window()
            w.open_participant()
            first = self.factory.made[0]
            first.finish()
            old = first.window
            self.select(w, 1)
            self.factory.log.clear()
            self.assertTrue(w.open_participant())
            self.assertEqual(self.factory.log, [("close asked", "viewer 1"), ("closed", "viewer 1"), ("made", "viewer 2"), ("started", "viewer 2")])
            self.assertFalse(old.isVisible())
            self.assertIsNone(first.window, "the closed window is let go")
            self.assertIs(w.launcher, self.factory.made[1])

        def test_a_viewer_that_refuses_to_close_stops_the_opening(self):
            w = self.window()
            w.open_participant()
            first = self.factory.made[0]
            first.finish()
            first.window.refuse = True
            self.select(w, 1)
            self.assertFalse(w.open_participant())
            self.assertEqual(len(self.factory.made), 1)
            self.assertIs(w.launcher, first)
            self.assertTrue(first.window.isVisible())
            self.assertIn("did not close, so P02 - 3 Jun 2031 was not opened", w.message.text())
            first.window.refuse = False
            self.assertTrue(w.open_participant())
            self.assertEqual(len(self.factory.made), 2)

        def test_a_viewer_the_person_closed_is_not_closed_again(self):
            w = self.window()
            w.open_participant()
            first = self.factory.made[0]
            first.finish()
            first.window.close()
            self.factory.log.clear()
            self.assertTrue(w.open_participant())
            self.assertEqual(self.factory.log, [("made", "viewer 2"), ("started", "viewer 2")])

        def test_a_viewer_that_still_loads_is_given_up_and_what_it_reports_late_opens_nothing(self):
            w = self.window()
            w.open_participant()
            first = self.factory.made[0]
            self.select(w, 1)
            self.factory.log.clear()
            self.assertTrue(w.open_participant())
            self.assertEqual(self.factory.log[:2], [("loading closed", "viewer 1"), ("made", "viewer 2")])
            self.assertIn("Opening P02", w.message.text())
            first.finish()                                                   # its worker had reported before it was closed
            self.assertEqual(self.factory.log[-2:], [("close asked", "viewer 1"), ("closed", "viewer 1")])
            self.assertFalse(first.window.isVisible())
            self.assertEqual(first.window.gpx, [])
            first.failed.emit("late trouble")
            first.abandoned.emit()
            self.assertIn("Opening P02", w.message.text())

        def test_a_viewer_that_cannot_open_the_file_says_so(self):
            w = self.window()
            w.open_participant()
            self.factory.made[0].failed.emit("The zip is damaged.")
            self.assertEqual(w.message.text(), "[!] P01 - 3 Jun 2031 could not be opened. The zip is damaged.")

        def test_a_loading_window_that_the_person_closes_is_said(self):
            w = self.window()
            w.open_participant()
            self.factory.made[0].load_window.close()
            self.assertIn("Opening P01 - 3 Jun 2031 was cancelled.", w.message.text())
            self.assertTrue(w.open_participant())

        def test_a_viewer_that_cannot_be_made_is_said(self):
            def broken(*args, **kwargs):
                raise RuntimeError("No video player can be made.")
            w = self.window(factory=broken)
            self.assertFalse(w.open_participant())
            self.assertIn("could not be opened. No video player can be made.", w.message.text())

        def test_nothing_to_open_without_an_export(self):
            w = self.window()
            self.select(w, 2)
            self.assertFalse(w.open_participant())
            w.list.openRequested.emit()
            self.assertEqual(self.factory.made, [])
            self.assertIn("no single eye-tracker export", w.message.text())

        def test_the_keys_of_an_open_viewer_do_not_act_from_the_study_window(self):
            """The viewer's keys (Space, the arrows, Home, A, 1 to 9, Delete ...) work from every window of the program: in the study window they must not."""
            asked = []
            w = self.window(choose_folder=lambda parent, start: asked.append(start) or "")
            w.open_participant()
            self.factory.made[0].finish()
            viewer = self.factory.made[0].window
            fired = []
            for keys in ("Space", "Left", "Right", "Shift+Left", "Shift+Right", "Home", "A", "Shift+A", "1", "Delete", "Ctrl+Z", "Ctrl+Q"):
                action = QAction(keys, viewer)
                action.setShortcut(QKeySequence(keys))
                action.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
                action.triggered.connect(lambda _c=False, keys=keys: fired.append(keys))
                viewer.addAction(action)
            none, shift, ctrl = Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.ControlModifier
            presses = ((Qt.Key.Key_Left, none), (Qt.Key.Key_Right, none), (Qt.Key.Key_Left, shift), (Qt.Key.Key_Right, shift), (Qt.Key.Key_Home, none), (Qt.Key.Key_Space, none),
                       (Qt.Key.Key_A, none), (Qt.Key.Key_A, shift), (Qt.Key.Key_1, none), (Qt.Key.Key_Delete, none), (Qt.Key.Key_Z, ctrl), (Qt.Key.Key_Q, ctrl))
            viewer.activateWindow()
            pump()
            QTest.keyClick(viewer, Qt.Key.Key_Left)
            self.assertEqual(fired, ["Left"], "the stand-in's keys do work in its own window")
            fired.clear()
            w.activateWindow()
            pump()
            for widget in (w.timeline, w.list, w.findings, w.day_btn):
                widget.setFocus()
                for key, mods in presses:
                    QTest.keyClick(widget, key, mods)
                    self.select(w, 0)
                self.assertEqual(fired, [], widget)
            w.timeline.setFocus()
            w.timeline.show_walk()
            before = w.timeline.view()
            QTest.keyClick(w.timeline, Qt.Key.Key_Right)
            self.assertGreater(w.timeline.view()[0], before[0], "the timeline has its arrow keys")
            QTest.keyClick(w.timeline, Qt.Key.Key_Home)
            self.assertEqual(w.timeline.view()[1] - w.timeline.view()[0], 86400)
            w.walk_btn.setFocus()
            QTest.keyClick(w.walk_btn, Qt.Key.Key_Space)
            self.assertEqual(w.timeline.view(), before, "Space presses the button")
            w.list.setFocus()
            QTest.keyClick(w.list, Qt.Key.Key_O, ctrl)
            pump()
            self.assertEqual(len(asked), 1, "the study window's own Ctrl+O still works")
            self.assertEqual(fired, [])

        def test_opening_while_the_earlier_viewer_asks_whether_to_close_does_not_open_twice(self):
            w = self.window()
            w.open_participant()
            first = self.factory.made[0]
            first.finish()
            again = []
            real_close = first.window.closeEvent

            def asks(ev):                                                  # a question on the screen runs the program's events: a second Enter may arrive
                again.append(w.open_participant())
                real_close(ev)
            first.window.closeEvent = asks
            self.select(w, 1)
            self.assertTrue(w.open_participant())
            self.assertEqual((again, len(self.factory.made)), ([False], 2))

        def test_closing_the_study_window_leaves_the_viewer_and_the_program_alone(self):
            w = self.window()
            w.open_participant()
            first = self.factory.made[0]
            first.finish()
            with mock.patch.object(QApplication, "quit") as quit_, mock.patch.object(QApplication, "exit") as exit_:
                self.assertTrue(w.close())
                pump()
            self.assertTrue(first.window.isVisible())
            self.assertNotIn(("close asked", "viewer 1"), self.factory.log)
            self.assertEqual((quit_.call_count, exit_.call_count), (0, 0))

    @unittest.skipUnless(HAVE_AV, "PyAV is needed to make the clip that the viewer plays")
    class RealViewer(QtCase):
        """The real window.Launcher with made-up recordings: the arguments fit it, the GPS route arrives, and the next participant closes the viewer."""

        def wait_for(self, signal_owner_check, seconds=60):
            loop, done = QEventLoop(), []
            tick = QTimer()
            tick.setInterval(20)

            def look():
                if signal_owner_check():
                    done.append(True)
                    loop.quit()
            tick.timeout.connect(look)
            guard = QTimer()
            guard.setSingleShot(True)
            guard.timeout.connect(loop.quit)
            tick.start()
            guard.start(seconds * 1000)
            loop.exec()
            tick.stop()
            guard.stop()
            self.assertTrue(done, "it did not happen in time")

        def test_two_participants_one_after_the_other(self):
            import qt_long_helpers as helpers
            import synthetic
            folder = fresh("real")
            folder.mkdir()
            one = helpers.neon_like_export(folder / "one.zip", n_frames=45)
            two = helpers.neon_like_export(folder / "two.zip", n_frames=45, seed=2)
            gpx = folder / "route.gpx"
            gpx.write_bytes(synthetic.build_gpx(start_ns=(one["start_ns"] // synthetic.NS) * synthetic.NS, seconds=30))
            info = made_up_study(str(folder))
            info.participants[0].zip_path, info.participants[0].gpx_path = one["path"], str(gpx)
            info.participants[1].zip_path = two["path"]
            from gazewake_qt import window as viewer
            ini = fresh("real.ini")
            w = sw.StudyWindow(self.themes, settings_path=str(ini), player_kind="pyav", folder=info.root, scan=returns(info),
                               annotations_dir=str(fresh("real marks")))
            self.addCleanup(data.set_annotations_dir, None)
            self.keep.append(w)
            w.show()
            self.settle(w)
            self.assertTrue(w.open_participant(), w.message.text())
            self.assertIsInstance(w.launcher, viewer.Launcher)
            self.wait_for(lambda: w.launcher.window is not None)
            first = w.launcher.window
            self.assertEqual(first.rec.label, "P01 - 3 Jun 2031")
            self.assertEqual(first.rec.session.tz, data.resolve_time_zone(TZ)[0])
            self.assertTrue(first.isVisible())
            self.wait_for(lambda: first.rec.route is not None)                 # the GPS file of the participant is on its map
            self.assertIn("is open in the viewer window", w.message.text())
            self.select(w, 1)
            self.assertTrue(w.open_participant(), w.message.text())
            self.assertFalse(first.isVisible())
            self.wait_for(lambda: w.launcher.window is not None)
            self.assertEqual(w.launcher.window.rec.label, "P02 - 3 Jun 2031")
            second = w.launcher.window
            second.activateWindow()
            pump()
            here = second.ctl.playhead_ms
            QTest.keyClick(second, Qt.Key.Key_Right)
            self.wait_for(lambda: second.ctl.playhead_ms > here)              # the real viewer's arrow key steps a picture in its own window ...
            here, marks = second.ctl.playhead_ms, len(second.marks.items())
            w.activateWindow()
            pump()
            w.timeline.setFocus()
            view = w.timeline.view()
            QTest.keyClick(w.timeline, Qt.Key.Key_Right)
            self.assertGreater(w.timeline.view()[0], view[0])
            for widget in (w.timeline, w.list):
                widget.setFocus()
                for key in (Qt.Key.Key_Left, Qt.Key.Key_Home, Qt.Key.Key_Space, Qt.Key.Key_A, Qt.Key.Key_1):
                    QTest.keyClick(widget, key)
            pump()
            self.assertEqual((second.ctl.playhead_ms, len(second.marks.items()), second.ctl.playing), (here, marks, False), "... and never from the study window")
            self.assertTrue(w.close_viewer())
            self.assertFalse(second.isVisible())
            pump()

    # -------------------------------------------------------------------------------------------------------------------------- the command line with Qt
    class StartWithStudy(QtCase):
        def setUp(self):
            super().setUp()
            self.app.setQuitOnLastWindowClosed(True)
            self.addCleanup(self.app.setQuitOnLastWindowClosed, False)
            self.addCleanup(data.set_annotations_dir, None)
            self.guard = QTimer()
            self.guard.setSingleShot(True)
            self.guard.timeout.connect(self.app.quit)
            self.addCleanup(self.guard.stop)
            self.guard.start(30_000)                                         # a test that never ends must not hang
            self.ini = str(fresh("cli.ini"))

        def test_the_window_gets_the_folder_and_the_settings_of_the_command_line(self):
            made = []

            class StandIn(QObject):
                studyLoaded = Signal(object)
                studyFailed = Signal(str)

                def __init__(self, thememgr, **kw):
                    super().__init__()
                    made.append((thememgr, kw))
                    self.shown = False

                def show(self):
                    self.shown = True

            started = []

            def hook(window):
                started.append(window)
                QTimer.singleShot(0, self.app.quit)
            with mock.patch.object(sw, "StudyWindow", StandIn), mock.patch.object(cli, "ask_for_zip") as ask:
                code = cli.main(["--study", "made up study", "--settings", self.ini, "--theme", "dark", "--player", "pyav", "--annotations-dir", "marks here"], on_started=hook)
            self.assertEqual(code, 0)
            ask.assert_not_called()
            (thememgr, kw), = made
            self.assertEqual(thememgr.name, "dark")
            self.assertEqual(kw, {"settings_path": self.ini, "player_kind": "pyav", "folder": os.path.abspath("made up study"), "annotations_dir": "marks here"})
            self.assertEqual((len(started), started[0].shown), (1, True))

        def run_real(self, scan, hook, folder="somewhere"):
            err = io.StringIO()
            with mock.patch.object(sw, "_default_scan", scan), contextlib.redirect_stderr(err):
                code = cli.main(["--study", str(fresh(folder)), "--settings", self.ini, "--theme", "light"], on_started=hook)
            return code, err.getvalue()

        def test_a_good_folder_ends_with_0_when_the_window_is_closed(self):
            info = made_up_study(str(fresh("main")))
            seen = {}

            def hook(window):
                seen["visible"] = window.isVisible()

                def loaded(got):
                    seen["info"] = got
                    QTimer.singleShot(0, window.close)                       # the last window: Qt ends the program
                window.studyLoaded.connect(loaded)
                self.keep.append(window)
            code, err = self.run_real(returns(info), hook)
            self.assertEqual((code, err), (0, ""))
            self.assertTrue(seen["visible"] and seen["info"] is info)
            self.assertTrue(self.guard.isActive(), "the close ended the program, not the guard")

        def test_a_folder_that_cannot_be_used_is_said_and_ends_with_2(self):
            def hook(window):
                window.studyFailed.connect(lambda _m: QTimer.singleShot(0, window.close))
                self.keep.append(window)
            code, err = self.run_real(raises(StudyError("No day folder was found.")), hook)
            self.assertEqual(code, 2)
            self.assertEqual(err.strip(), "This study folder cannot be used: No day folder was found.")

        def test_another_folder_read_afterwards_ends_with_0(self):
            info = made_up_study(str(fresh("later")))
            calls = []

            def scan(folder, progress=None, cancelled=None):
                calls.append(folder)
                if len(calls) == 1:
                    raise StudyError("No day folder was found.")
                return info

            def hook(window):
                window.studyFailed.connect(lambda _m: QTimer.singleShot(0, lambda: window.open_folder(info.root)))
                window.studyLoaded.connect(lambda _i: QTimer.singleShot(0, window.close))
                self.keep.append(window)
            code, _err = self.run_real(scan, hook)
            self.assertEqual((code, len(calls)), (0, 2))

        def test_an_unknown_zone_or_a_player_that_cannot_be_made_is_refused_before_any_window(self):
            if data.resolve_time_zone(None)[1]:
                self.skipTest("this PC has no time zone rules")
            err = io.StringIO()
            with mock.patch.object(sw, "StudyWindow") as window, contextlib.redirect_stderr(err):
                self.assertEqual(cli.main(["--study", "x", "--tz", "Nowhere/Atlantis"]), 2)
            window.assert_not_called()
            self.assertIn("--tz:", err.getvalue())

        def test_without_zip_and_without_study_the_file_dialog_asks_as_before(self):
            with mock.patch.object(sw, "StudyWindow") as window, mock.patch.object(cli, "ask_for_zip", return_value="") as ask:
                code = cli.main(["--settings", self.ini, "--theme", "light"], on_started=lambda _l: self.fail("no window may open"))
            self.assertEqual(code, 0)
            ask.assert_called_once_with()
            window.assert_not_called()

else:
    class NeedsPySide6(unittest.TestCase):
        @unittest.skip("PySide6 is not installed here: the study window and its timeline are tested with the virtual environment of the desktop app")
        def test_the_study_window_needs_pyside6(self):
            pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
