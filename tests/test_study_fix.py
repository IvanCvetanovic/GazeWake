"""The "Fix time" dialog (gazewake_qt/study_fix.py). The studies are made up while the tests run (study_synthetic.py, days in 2031) and are read by the real
study scan; changes are saved by the real store into the made-up study. A stand-in replaces the scan or the store only where a test must hold a reading back or
make something fail.

Qt runs on the offscreen platform only: no window is ever shown on the real desktop, no real mouse or key input is sent to the system (events are made here and
handed to widgets of this process) and every question is answered by the test.

Run (default Python: the rules about the files run, the Qt tests skip):   python -I -B -X utf8 tests/test_study_fix.py
Run (the virtual environment of the desktop app, everything):             <venv>/Scripts/python.exe -I -B -X utf8 tests/test_study_fix.py
"""
import ast
import datetime as dt
import os
import sys
import tempfile
import threading
import time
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

import study_synthetic as ss  # noqa: E402
from gazewake_qt import study_corrections, study_scan  # noqa: E402
from gazewake_qt.study_model import Correction, Finding, ParticipantInfo, SourceInfo, Span, StudyError, StudyInfo, StudySettings  # noqa: E402

D1, D2 = "2031-03-04", "2031-03-05"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
STATE: dict = {}


def setUpModule():
    STATE["tmp"] = tempfile.TemporaryDirectory(prefix="gw_study_fix_")
    STATE["env"] = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(Path(STATE["tmp"].name) / "home"), "GAZEWAKE_QT_SCREEN": "2560x1440"})
    STATE["env"].start()


def tearDownModule():
    STATE["env"].stop()
    STATE["tmp"].cleanup()


# ------------------------------------------------------------------------------------------------------------------------------ without Qt
class SourceRules(unittest.TestCase):
    def test_the_files_are_ascii_with_lf_line_ends_and_small(self):
        for rel in ("gazewake_qt/study_fix.py", "gazewake_qt/study_scan.py", "tests/test_study_fix.py"):
            raw = (ROOT / rel).read_bytes()
            self.assertNotIn(b"\r", raw, rel)
            raw.decode("ascii")
            self.assertLess(len(raw), 200_000, rel)

    def test_the_study_window_can_import_the_dialog_without_a_circle_and_without_loading_the_scan(self):
        tree = ast.parse((ROOT / "gazewake_qt" / "study_fix.py").read_bytes())
        top = []
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                top += [node.module or ""] + [a.name for a in node.names]
            elif isinstance(node, ast.Import):
                top += [a.name for a in node.names]
        self.assertFalse({"study_window", "study_scan", "study_readers", "study_checks", "window"} & set(top), top)


if HAVE_QT:
    from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt, QTimer
    from PySide6.QtGui import QGuiApplication, QKeyEvent, QKeySequence, QShortcut
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QLineEdit, QMessageBox, QWidget

    from gazewake_qt import appearance, theme
    from gazewake_qt import study_fix as fix

    def app() -> QApplication:
        appearance.prepare_offscreen()
        return appearance.make_app(["test"])

    def pump() -> None:
        QCoreApplication.processEvents()

    _TICK = threading.Event()                                        # never set: waiting for it lets the worker threads run (QTest.qWait would not)

    def idle(milliseconds: int) -> None:
        """Let time pass while events are handled and the worker threads go on."""
        until = time.monotonic() + milliseconds / 1000.0
        pump()
        while time.monotonic() < until:
            _TICK.wait(0.002)
            pump()

    def today() -> set:
        """How today may be written (the day on the study's clock can differ from the PC's around midnight)."""
        now = dt.datetime.now(dt.timezone.utc)
        return {f"{d.day} {MONTHS[d.month - 1]} {d.year}" for d in (now - dt.timedelta(minutes=5), now, now + dt.timedelta(hours=2))}

    class Recorded:
        """The real scan, which writes down every preview it is asked for."""

        def __init__(self):
            self.previews: list = []

        def __call__(self, folder, progress=None, cancelled=None, preview=()):
            self.previews.append(tuple(preview))
            return study_scan.scan_study(folder, progress=progress, cancelled=cancelled, preview=preview)

    class Held:
        """A scan that waits until the test releases that call, or until it is asked to stop. `hold(preview)` says which calls wait (default: every one)."""

        def __init__(self, hold=None):
            self.calls: list = []
            self.hold = hold

        def __call__(self, folder, progress=None, cancelled=None, preview=()):
            call = types.SimpleNamespace(preview=tuple(preview), release=threading.Event(), started=threading.Event(), stopped=False, ended=threading.Event(),
                                         thread=threading.current_thread())
            self.calls.append(call)
            try:
                progress(0.25, "Reading P01: the GPS track")
                call.started.set()
                if self.hold is None or self.hold(call.preview):
                    until = time.monotonic() + 60
                    while not call.release.wait(0.005):
                        if cancelled():
                            call.stopped = True
                            raise study_scan.StudyCancelled()
                        if time.monotonic() > until:
                            raise AssertionError("the test never let the reading go on")
                return study_scan.scan_study(folder, cancelled=cancelled, preview=preview)
            finally:
                call.ended.set()

    class QtCase(unittest.TestCase):
        @classmethod
        def setUpClass(cls):
            cls.app = app()
            if QGuiApplication.platformName() != "offscreen":
                raise AssertionError("these tests run on the offscreen platform only")

        def setUp(self):
            self.app.setQuitOnLastWindowClosed(False)
            self.themes = appearance.ThemeManager(self.app, "light")
            temp = tempfile.TemporaryDirectory(prefix="gazewake-fix-")
            self.addCleanup(temp.cleanup)
            self.tmp = Path(temp.name)
            self.root = self.tmp / "x" / "y" / "z" / "study"          # the search for an older program's files looks a few folders upwards
            self.root.mkdir(parents=True)
            self.keep: list = []
            self.addCleanup(self.tidy)

        def tidy(self):
            for w in self.keep:
                if isinstance(w, fix.FixTimeDialog):
                    self.assertTrue(w.shutdown(), "every worker ended")
                w.close()
                w.deleteLater()
            self.keep.clear()
            pump()
            self.app.setStyleSheet("")
            theme.set_current(theme.LIGHT)

        def build(self, days=None, **options):
            return ss.build_study(self.root, days, **options)

        def late_gps(self, hours: int = 2):
            """One day, two participants; the phone of P01 wrote times that are `hours` too late."""
            return self.build([ss.Day(ss.DAY1, [ss.Person("P01", "10:00", gps_shift_s=hours * 3600), ss.Person("P02", "13:30")])])

        def read(self) -> StudyInfo:
            return study_scan.scan_study(self.root)

        def dialog(self, info=None, pid: str = "P01", **options):
            info = info if info is not None else self.read()
            participant = next(p for p in info.participants if p.pid == pid)
            options.setdefault("debounce_ms", 10)
            options.setdefault("confirm", lambda *_a: self.fail("a question that the test did not expect"))
            d = fix.FixTimeDialog(info, participant, thememgr=self.themes, **options)
            self.keep.append(d)
            self.changes: list = []
            d.changed.connect(lambda: self.changes.append(1))
            d.show()
            pump()
            return d

        def wait(self, condition, what: str = "the condition", seconds: float = 30.0):
            until = time.monotonic() + seconds
            pump()
            while not condition():
                if time.monotonic() > until:
                    self.fail(f"waited in vain for {what}")
                _TICK.wait(0.002)
                pump()

        def settle(self, d):
            self.wait(lambda: not d.busy, "the dialog to finish reading")
            pump()

        def put(self, d, shift: int):
            """Set the boxes as a person does, one after the other."""
            (d.earlier_btn if shift < 0 else d.later_btn).setChecked(True)
            size = abs(shift)
            d.hours.setValue(size // 3600)
            d.minutes.setValue(size % 3600 // 60)
            d.seconds.setValue(size % 60)

        def ready(self, d, shift: int, reason: str = "The phone was set to another time zone"):
            """A change that can be saved."""
            self.put(d, shift)
            d.reason_edit.setText(reason)
            self.settle(d)
            self.assertTrue(d.save_btn.isEnabled(), d.message.text())

        def check_text(self, d) -> str:
            return " ".join(d.check_view.toPlainText().split())

        def shown_preview(self, d) -> bool:
            return d.preview_stack.currentWidget() is d.new_timeline

        def visible_devices(self, d) -> list:
            return [s for s, b in d.device_buttons.items() if b.isVisibleTo(d)]

    # -------------------------------------------------------------------------------------------------------------------------- the rules, alone
    def person(pid="P01", day=D1, findings=(), **sources) -> ParticipantInfo:
        """sources: source -> (status, files, spans); a source that is not named has nothing."""
        made = {}
        for name in ("eye", "gps", "wrist", "air", "weather"):
            status, files, spans = sources.get(name, ("missing", [], []))
            made[name] = SourceInfo(name, status, files, spans)
        return ParticipantInfo(pid, day, f"{day}/{pid}", made, None, list(findings))


    def study(*people, corrections=()) -> StudyInfo:
        return StudyInfo("root", "root", StudySettings(), list(people), [], None, list(corrections))


    def record(source="gps", pid="P01", shift=-3600, day=D1, number=1, made="2031-03-06T10:00:00Z", removed=None) -> Correction:
        return Correction(f"{number:016x}", source, day, None if source == "air" else pid, shift, "why", made, removed)


    HAS = ("ok", ["file"], [Span(100, 200)])


    class Rules(unittest.TestCase):
        def test_devices_with_data_are_listed_and_never_the_eye_tracker(self):
            p = person(eye=HAS, gps=HAS, wrist=HAS, air=HAS, weather=HAS)
            self.assertEqual(fix.devices_of(study(p), p), ["gps", "wrist", "air"])
            p = person(eye=HAS, wrist=HAS)
            self.assertEqual(fix.devices_of(study(p), p), ["wrist"])
            p = person(gps=("problem", [], []), wrist=("problem", ["broken.csv"], []), air=("check", ["day.csv"], []))
            self.assertEqual(fix.devices_of(study(p), p), ["air"], "two files, an unreadable one, and one that holds nothing on this day but was read")
            p = person(gps=("problem", ["short.gpx"], [Span(1, 2)]))
            self.assertEqual(fix.devices_of(study(p), p), ["gps"])

        def test_a_device_with_a_change_in_force_is_listed_without_data(self):
            p = person()
            info = study(p, corrections=[record("wrist"), record("air", number=2)])
            self.assertEqual(fix.devices_of(info, p), ["wrist", "air"])
            for gone in (record("gps", removed="2031-03-07T10:00:00Z"), record("gps", pid="P02"), record("gps", day=D2)):
                self.assertEqual(fix.devices_of(study(p, corrections=[gone]), p), [], gone)

        def test_the_changes_of_a_device_are_those_that_move_it_for_this_participant_oldest_first(self):
            p = person()
            mine = record("gps", number=1, made="2031-03-08T10:00:00Z")
            older = record("gps", number=2, made="2031-03-07T10:00:00Z")
            others = [record("gps", pid="P02", number=3), record("gps", day=D2, number=4), record("wrist", number=5),
                      record("gps", number=6, removed="2031-03-09T10:00:00Z")]
            info = study(p, corrections=[mine, older, *others])
            self.assertEqual(fix.changes_of(info, p, "gps"), [older, mine])
            shared = record("air", number=7)
            second = person("P02")
            self.assertEqual(fix.changes_of(study(p, second, corrections=[shared]), second, "air"), [shared])
            self.assertEqual(fix.day_people(study(p, second, person("P03", D2), person("P02")), D1), ["P01", "P02"])

        def test_the_device_chosen_at_the_start_is_that_of_the_first_suggestion(self):
            eye = Finding("problem", "EYE_NO_OVERLAP", "t", "eye", 7200)
            gps = Finding("check", "GPS_SHIFT", "t", "gps", -7200)
            wrist = Finding("check", "WRIST_LITTLE", "t", "wrist", 3600)
            air = Finding("check", "AIR_CLOCK", "t", "air", 3600)
            plain = Finding("check", "WRIST_LITTLE", "t", "wrist")
            every = ["gps", "wrist", "air"]
            for findings, devices, expected in (((eye, gps, wrist), every, "gps"), ((eye, wrist), every, "gps"), ((plain, wrist, air), every, "wrist"),
                                                ((air, wrist), every, "air"), ((plain,), every, "gps"), ((), ["wrist", "air"], "wrist"), ((), [], None),
                                                ((eye, wrist), ["wrist"], "wrist")):
                p = person(findings=findings)
                self.assertEqual(fix.preferred_device(study(p), p, devices), expected, [f.code for f in findings])
            p = person()
            self.assertEqual(fix.preferred_device(study(p, corrections=[record("air")]), p, every), "air", "without a suggestion: where a change is")

        def test_the_suggested_shift_of_each_device(self):
            eye = Finding("problem", "EYE_NO_OVERLAP", "t", "eye", 7200)
            p = person(findings=[eye])
            for source in ("gps", "wrist", "air"):
                self.assertIsNone(fix.suggested_shift(study(p), p, source), "the shift of the eye recording is never turned into one of a device")
            p = person(findings=[eye, Finding("check", "GPS_SHIFT", "t", "gps", -7200), Finding("check", "WRIST_LITTLE", "t", "wrist", 3600),
                                 Finding("check", "AIR_LITTLE", "t", "air", 10800), Finding("check", "AIR_CLOCK", "t", "air", -3600)])
            info = study(p)
            self.assertEqual([fix.suggested_shift(info, p, s) for s in ("gps", "wrist", "air")], [-7200, 3600, -3600])
            little = person(findings=[Finding("check", "AIR_LITTLE", "t", "air", 10800), Finding("check", "WRIST_LITTLE", "t", "wrist")])
            self.assertEqual([fix.suggested_shift(study(little), little, s) for s in ("wrist", "air")], [None, 10800])
            walker = person("P02", findings=[Finding("check", "AIR_CLOCK", "t", "air", -3600), Finding("check", "WRIST_LITTLE", "t", "wrist", 60)])
            info = study(little, walker, person("P03", D2, findings=[Finding("check", "AIR_CLOCK", "t", "air", 7200)]))
            self.assertEqual(fix.suggested_shift(info, little, "air"), -3600, "judged from the walks that share the file")
            self.assertIsNone(fix.suggested_shift(info, little, "wrist"))

        def test_the_shown_stretch_holds_the_walk_the_eye_recording_and_the_device_before_and_after(self):
            before = person(eye=("ok", ["z"], [Span(1000, 2000)]), gps=("ok", ["g"], [Span(8200, 9200)]), air=("ok", ["a"], [Span(0, 90000)]))
            before.walk = Span(8200, 9200, "walk")
            after = person(eye=("ok", ["z"], [Span(1000, 2000)]), gps=("ok", ["g"], [Span(900, 1900)]))
            after.walk = Span(900, 1900, "walk")
            self.assertEqual(fix.common_view([before], "gps", 100), (900.0, 9300.0))
            self.assertEqual(fix.common_view([before, after], "gps", 100), (800.0, 9300.0))
            self.assertEqual(fix.common_view([before], "air", 0), (0.0, 90000.0))
            self.assertIsNone(fix.common_view([person()], "gps", 100))

        def test_the_text_of_the_data_check(self):
            note = Finding("note", "NAME_CHANGED", "A folder was read as P01.", None)
            corrected = Finding("note", "CORRECTED", "The times were moved.", "gps")
            p = person(findings=[note, corrected])
            text = fix.check_html([p], theme.LIGHT, "Now")
            self.assertIn(fix.NO_PROBLEM, text)
            self.assertIn("A folder was read as P01.", text)
            self.assertNotIn("The times were moved.", text)
            self.assertNotIn("<b>P01</b>", text)
            p.findings.append(Finding("check", "X", "The file <x> & more.", "wrist"))
            p.findings.append(Finding("problem", "Y", "Broken.", None))
            text = fix.check_html([p, person("P02")], theme.LIGHT, "With", named=True)
            self.assertEqual(text.count(fix.NO_PROBLEM), 1, "only for P02")
            self.assertIn("Wristband: The file &lt;x&gt; &amp; more.", text)
            self.assertLess(text.index("Broken."), text.index("The file &lt;x&gt;"), "problems first")
            self.assertLess(text.index("<b>P01</b>"), text.index("<b>P02</b>"))

    # -------------------------------------------------------------------------------------------------------------------------- the GPS two hours late
    class GpsTwoHoursLate(QtCase):
        def test_it_opens_on_the_gps_and_says_that_the_files_never_change(self):
            self.late_gps()
            before = ss.snapshot(self.tmp)
            d = self.dialog()
            self.assertEqual((d.device(), d.pid, d.day, d.shift_s()), ("gps", "P01", D1, 0))
            self.assertEqual(d.heading.text(), "P01, 4 Mar 2031")
            self.assertEqual(d.intro.text(), "Moving a device's times never changes its files. You can take a change back at any time.")
            self.assertEqual(self.visible_devices(d), ["gps", "wrist", "air"])
            self.assertEqual([d.device_buttons[s].text() for s in ("gps", "wrist", "air")],
                             ["Phone GPS", "Wristband", "Air sensor file of 4 Mar 2031\n(shared by P01, P02)"])
            self.assertTrue(d.device_buttons["gps"].isChecked())
            self.assertEqual(d.eye_label.text(), fix.EYE_SENTENCE)
            self.assertIn("reference", fix.EYE_SENTENCE)
            self.assertIn("move the GPS track", fix.EYE_SENTENCE)
            self.assertTrue(d.suggest_btn.isVisible())
            self.assertEqual(d.suggest_btn.text(), "Use the suggested shift (-2 h)")
            self.assertEqual(d.reason_edit.placeholderText(), "for example: the phone was set to another time zone")
            self.assertEqual(d.reason_edit.maxLength(), 500)
            self.assertEqual([(b.minimum(), b.maximum()) for b in (d.hours, d.minutes, d.seconds)], [(0, 23), (0, 59), (0, 59)])
            self.assertTrue(d.no_changes.isVisible())
            self.assertEqual((d.take_back_buttons, d.air_note.isVisible()), ([], False))
            self.assertFalse(d.save_btn.isEnabled())
            self.assertFalse(d.busy, "nothing is read before a shift is set")
            self.assertFalse(self.shown_preview(d))
            self.assertEqual(d.waiting_label.text().splitlines(), ["Set on the left how far to move the times.", "The change is then shown here."])
            self.assertEqual(d.message.text(), "To save a change, first set how far to move the times.")
            self.assertIn("What the data check says now", self.check_text(d))
            self.assertIn("less than 1 minute in common", self.check_text(d))
            self.assertEqual(ss.snapshot(self.tmp), before)

        def test_the_suggested_shift_only_fills_the_boxes(self):
            self.late_gps()
            before = ss.snapshot(self.tmp)
            scan = Recorded()
            d = self.dialog(scan=scan, add=lambda *_a: self.fail("nothing may be saved"))
            d.suggest_btn.click()
            self.assertEqual((d.earlier_btn.isChecked(), d.hours.value(), d.minutes.value(), d.seconds.value(), d.shift_s()), (True, 2, 0, 0, -7200))
            self.assertFalse(d.save_btn.isEnabled())
            self.assertEqual(d.reason_edit.text(), "")
            self.settle(d)
            self.assertEqual(len(scan.previews), 1)
            self.assertFalse(d.save_btn.isEnabled(), "there is no reason yet")
            self.assertEqual(d.message.text(), "To save, write a short reason.")
            self.assertEqual((self.changes, ss.snapshot(self.tmp)), ([], before))

        def test_the_preview_shows_the_corrected_walk_and_no_eye_finding_and_writes_nothing(self):
            built = self.late_gps()
            truth = built.person("P01")
            before = ss.snapshot(self.tmp)
            d = self.dialog()
            d.suggest_btn.click()
            self.settle(d)
            self.assertTrue(self.shown_preview(d))
            self.assertEqual(d.new_timeline.participant.walk, Span(truth.start_s, truth.end_s, "walk"))
            self.assertEqual(d.now_timeline.participant.walk, Span(truth.start_s + 7200, truth.end_s + 7200, "walk"))
            self.assertFalse([f for f in d.new_timeline.participant.findings if f.code.startswith("EYE_") or f.code == "GPS_SHIFT"])
            text = self.check_text(d)
            self.assertIn("What the data check says with the change", text)
            self.assertIn(fix.NO_PROBLEM, text)
            for gone in ("in common", "may be shifted", "preview, not saved", "P02"):
                self.assertNotIn(gone, text)
            self.assertEqual(d.new_label.text(), "With the change (preview, not saved)")
            # both timelines show one stretch of time that holds the walk as it is and as it would be
            self.assertEqual(d.now_timeline.view(), d.new_timeline.view())
            self.assertEqual(d.now_timeline.view(), (truth.eye[0] - 30 - 300, truth.end_s + 7200 + 300))
            d.new_timeline.zoom(0.5)
            self.assertEqual(d.now_timeline.view(), d.new_timeline.view())
            d.now_timeline.pan(600)
            self.assertEqual(d.now_timeline.view(), d.new_timeline.view())
            d.now_timeline.show_whole_day()
            self.assertEqual(d.now_timeline.view(), d.new_timeline.view())
            self.assertEqual(ss.snapshot(self.tmp), before)
            self.assertEqual(d.info.corrections, [])

        def test_saving_needs_a_reason_and_writes_only_the_file_of_changes(self):
            built = self.late_gps()
            truth = built.person("P01")
            before = ss.snapshot(self.tmp)
            d = self.dialog()
            d.suggest_btn.click()
            self.settle(d)
            for blank in ("", "   "):
                d.reason_edit.setText(blank)
                self.assertFalse(d.save_btn.isEnabled(), repr(blank))
                self.assertFalse(d.save())
            d.reason_edit.setText("  The phone was set to another time zone  ")
            self.assertTrue(d.save_btn.isEnabled())
            self.assertEqual(d.message.text(), "Nothing is saved until you press \"Save change\".")
            self.assertEqual(ss.snapshot(self.tmp), before, "nothing yet")
            d.save_btn.click()
            self.assertEqual(self.changes, [1])
            self.assertFalse(d.save_btn.isEnabled())
            self.assertEqual((d.shift_s(), d.reason_edit.text()), (0, ""), "the same change cannot be saved a second time")
            self.settle(d)
            after = ss.snapshot(self.tmp)
            own = os.path.join("x", "y", "z", "study", "_gazewake")
            added = os.path.join(own, "corrections.json")
            self.assertEqual(sorted(set(after) - set(before)), [added])
            self.assertEqual({k for k in before if before[k] != after[k]}, {own}, "only the folder that holds the new file")
            (saved,) = study_corrections.load(self.root)
            self.assertEqual((saved.source, saved.pid, saved.day, saved.shift_s, saved.reason, saved.removed_utc),
                             ("gps", "P01", D1, -7200, "The phone was set to another time zone", None))
            # the dialog shows the new state
            self.assertEqual(d.info.corrections, [saved])
            self.assertEqual(d.participant.walk, Span(truth.start_s, truth.end_s, "walk"))
            self.assertEqual(d.now_timeline.participant.walk, d.participant.walk)
            self.assertEqual((d.device(), d.suggest_btn.isVisible(), d.no_changes.isVisible()), ("gps", False, False))
            (words,) = [x.text() for x in d.change_labels]
            first, second = words.split("\n")
            self.assertTrue(first.startswith("Moved 2 hours earlier (saved ") and any(day in first for day in today()), words)
            self.assertEqual(second, "Reason: The phone was set to another time zone")
            self.assertEqual([b.text() for b in d.take_back_buttons], ["Take back"])
            self.assertEqual(d.message.text(), "Saved: the phone GPS times are moved 2 hours earlier. The files were not changed.")
            self.assertIn("What the data check says now", self.check_text(d))
            self.assertIn(fix.NO_PROBLEM, self.check_text(d))
            self.assertFalse(self.shown_preview(d))
            # what the study window reads next
            again = self.read()
            self.assertEqual([f.code for f in again.participants[0].findings], ["CORRECTED"])

        def test_taking_a_change_back_asks_first_and_restores_the_finding(self):
            built = self.late_gps()
            truth = built.person("P01")
            made = study_corrections.add(self.root, "gps", D1, "P01", -7200, "Wrong zone <b>", now=ss.local_s("2031-03-06", "12:00"))
            asked: list = []
            answer = [False]

            def confirm(parent, question, details):
                asked.append((parent, question, details))
                return answer[0]

            d = self.dialog(confirm=confirm)
            self.assertEqual((d.device(), len(d.take_back_buttons)), ("gps", 1))
            self.assertEqual(d.change_labels[0].text(), "Moved 2 hours earlier (saved 6 Mar 2031).\nReason: Wrong zone <b>")
            self.assertEqual(d.change_labels[0].textFormat(), Qt.TextFormat.PlainText)
            before = ss.snapshot(self.tmp)
            d.take_back_buttons[0].click()
            self.assertEqual(len(asked), 1)
            self.assertIs(asked[0][0], d)
            self.assertEqual(asked[0][1], "Take back this change?")
            for word in ("Phone GPS", "4 Mar 2031", "2 hours earlier", "Wrong zone <b>", "files are not changed"):
                self.assertIn(word, asked[0][2])
            self.assertEqual((self.changes, ss.snapshot(self.tmp), d.busy), ([], before, False))
            answer[0] = True
            d.take_back_buttons[0].click()
            self.assertEqual(self.changes, [1])
            self.settle(d)
            (kept,) = study_corrections.load(self.root)
            self.assertEqual((kept.id, kept.shift_s, bool(kept.removed_utc)), (made.id, -7200, True))
            self.assertEqual((d.take_back_buttons, d.no_changes.isVisible(), d.info.corrections), ([], True, []))
            self.assertEqual(d.participant.walk.start_s, truth.start_s + 7200)
            self.assertIn("EYE_NO_OVERLAP", [f.code for f in d.participant.findings])
            self.assertIn("less than 1 minute in common", self.check_text(d))
            self.assertEqual(d.suggest_btn.text(), "Use the suggested shift (-2 h)")
            self.assertEqual(d.message.text(), "Taken back: the phone GPS times are no longer moved 2 hours earlier. The files were not changed.")

        def test_a_change_in_the_boxes_is_looked_at_again_after_another_was_taken_back(self):
            built = self.late_gps()
            study_corrections.add(self.root, "gps", D1, "P01", -3600, "first half")
            scan = Recorded()
            d = self.dialog(scan=scan, confirm=lambda *_a: True)
            self.ready(d, -3600, "second half")
            self.assertEqual(d.new_timeline.participant.walk.start_s, built.person("P01").start_s)
            d.take_back_buttons[0].click()
            self.assertFalse(d.save_btn.isEnabled(), "the preview was of another state")
            self.assertFalse(self.shown_preview(d))
            self.settle(d)
            self.assertEqual([len(p) for p in scan.previews], [1, 0, 1])
            self.assertEqual(d.new_timeline.participant.walk.start_s, built.person("P01").start_s + 3600)
            self.assertTrue(d.save_btn.isEnabled())

        def test_two_changes_are_listed_and_each_is_taken_back_alone(self):
            self.late_gps()
            study_corrections.add(self.root, "gps", D1, "P01", -3600, "one", now=1000)
            study_corrections.add(self.root, "gps", D1, "P01", -45, "two", now=2000)
            study_corrections.add(self.root, "wrist", D1, "P01", 60, "band", now=3000)
            d = self.dialog(confirm=lambda *_a: True)
            self.assertEqual([x.text().split("\n")[1] for x in d.change_labels], ["Reason: one", "Reason: two"])
            self.assertIn("45 seconds earlier", d.change_labels[1].text())
            d.take_back_buttons[1].click()
            self.settle(d)
            self.assertEqual([x.text().split("\n")[1] for x in d.change_labels], ["Reason: one"])
            d.device_buttons["wrist"].click()
            self.assertEqual([x.text().split("\n")[1] for x in d.change_labels], ["Reason: band"])
            self.assertIn("1 minute later", d.change_labels[0].text())

    # -------------------------------------------------------------------------------------------------------------------------- the other devices
    class OtherDevices(QtCase):
        def test_the_air_file_of_the_day_is_changed_for_everyone_who_shares_it(self):
            days = [ss.Day(ss.DAY1, [ss.Person("P01", "10:00"), ss.Person("P02", "13:30")], air_clock_error_s=7200),
                    ss.Day(ss.DAY2, [ss.Person("P03", "09:00")])]
            self.build(days)
            scan = Recorded()
            d = self.dialog(pid="P02", scan=scan)
            self.assertEqual(d.device(), "air")
            self.assertEqual(d.device_buttons["air"].text(), "Air sensor file of 4 Mar 2031\n(shared by P01, P02)")
            self.assertTrue(d.air_note.isVisible())
            self.assertEqual(d.air_note.text(), "This moves the air sensor times for everyone on this day: P01, P02.")
            self.assertEqual(d.suggest_btn.text(), "Use the suggested shift (-2 h)")
            text = self.check_text(d)
            self.assertIn("P01", text)
            self.assertEqual(text.count("may be shifted by about 2 hours"), 2)
            d.suggest_btn.click()
            d.reason_edit.setText("Set to summer time")
            self.settle(d)
            (record_,) = scan.previews[-1]
            self.assertEqual((record_.source, record_.day, record_.pid, record_.shift_s, record_.removed_utc), ("air", D1, None, -7200, None))
            text = self.check_text(d)
            self.assertEqual(text.count(fix.NO_PROBLEM), 2)
            self.assertLess(text.index("P01"), text.index("P02"))
            self.assertNotIn("P03", text)
            # the whole day of the file is in view, before and after
            self.assertEqual(d.now_timeline.view(), d.new_timeline.view())
            self.assertEqual(d.now_timeline.view(), (ss.local_s(D1, "06:00") - 300, ss.local_s(D1, "20:00") + 300))      # written 2 h late: 08:00 to 20:00
            d.save_btn.click()
            self.settle(d)
            (saved,) = study_corrections.load(self.root)
            self.assertEqual((saved.source, saved.day, saved.pid, saved.shift_s), ("air", D1, None, -7200))
            self.assertEqual(d.message.text(), "Saved: the air sensor times of 4 Mar 2031 are moved 2 hours earlier. The files were not changed.")
            info = self.read()
            self.assertEqual({(p.pid, f.code) for p in info.participants for f in p.findings}, {("P01", "CORRECTED"), ("P02", "CORRECTED")})
            # the other participant of the day sees the change and can take it back, with a warning about who is concerned
            asked: list = []
            other = self.dialog(info, "P01", confirm=lambda _p, _q, details: asked.append(details) or True)
            self.assertEqual((other.device(), len(other.take_back_buttons)), ("air", 1))
            other.take_back_buttons[0].click()
            self.assertIn("everyone on this day: P01, P02", asked[0])
            self.settle(other)
            self.assertIsNotNone(study_corrections.load(self.root)[0].removed_utc)
            self.assertIn("may be shifted", self.check_text(other))
            third = self.dialog(self.read(), "P03")
            self.assertEqual(third.device_buttons["air"].text(), "Air sensor file of 5 Mar 2031\n(used by P03)")

        def test_the_wristband_of_one_participant(self):
            built = self.build([ss.Day(ss.DAY1, [ss.Person("P01", "10:00", wrist_shift_s=7200), ss.Person("P02", "13:30")])])
            d = self.dialog()
            self.assertEqual((d.device(), d.suggest_btn.text()), ("wrist", "Use the suggested shift (-2 h)"))
            d.suggest_btn.click()
            d.reason_edit.setText("The band was set wrong")
            self.settle(d)
            truth = built.person("P01")
            self.assertEqual(d.new_timeline.participant.sources["wrist"].spans[0], Span(truth.wrist[0] - 7200, truth.wrist[1] - 7200))
            self.assertIn(fix.NO_PROBLEM, self.check_text(d))
            self.assertNotIn("P02", self.check_text(d))
            d.save_btn.click()
            self.settle(d)
            (saved,) = study_corrections.load(self.root)
            self.assertEqual((saved.source, saved.pid, saved.shift_s), ("wrist", "P01", -7200))
            self.assertEqual(d.message.text(), "Saved: the wristband times are moved 2 hours earlier. The files were not changed.")

        def test_a_later_shift_with_minutes_and_seconds(self):
            built = self.build()
            d = self.dialog()
            d.device_buttons["wrist"].click()
            self.ready(d, 5430, "test")
            d.save_btn.click()
            self.settle(d)
            self.assertEqual(study_corrections.load(self.root)[0].shift_s, 5430)
            self.assertEqual(d.participant.sources["wrist"].spans[0].start_s, built.person("P01").wrist[0] + 5430)
            self.assertIn("1 hour 30 minutes 30 seconds later", d.message.text())

        def test_only_devices_with_data_can_be_chosen(self):
            self.build([ss.Day(ss.DAY1, [ss.Person("P01", wrist="none")], air=None)])
            d = self.dialog()
            self.assertEqual((self.visible_devices(d), d.device(), d.nothing_label.isVisible()), (["gps"], "gps", False))
            self.assertFalse(d.suggest_btn.isVisible(), "nothing is wrong, so nothing is suggested")

        def test_a_participant_with_nothing_to_move(self):
            self.build([ss.Day(ss.DAY1, [ss.Person("P01", wrist="none", gps=False)], air=None)])
            scan = Recorded()
            d = self.dialog(scan=scan)
            self.assertEqual((self.visible_devices(d), d.device()), ([], None))
            self.assertTrue(d.nothing_label.isVisible())
            self.assertFalse(d.new_box.isEnabled())
            self.put(d, 3600)
            d.reason_edit.setText("x")
            self.settle(d)
            self.assertEqual((scan.previews, d.save_btn.isEnabled(), d.save()), ([], False, False))
            self.assertIn("nothing to move", d.message.text())

    # -------------------------------------------------------------------------------------------------------------------------- when Save may be pressed
    class SaveRules(QtCase):
        def setUp(self):
            super().setUp()
            self.late_gps()
            self.info = self.read()

        def test_save_waits_for_the_preview_of_exactly_these_values(self):
            scan = Held()
            d = self.dialog(self.info, scan=scan)
            d.reason_edit.setText("why")
            self.put(d, -7200)
            self.assertFalse(d.save_btn.isEnabled())
            self.assertTrue(d.busy)
            self.wait(lambda: scan.calls and scan.calls[-1].started.is_set(), "the reading")
            self.wait(lambda: "GPS track" in d.waiting_label.text(), "the progress")
            self.assertTrue(d.waiting_label.text().startswith("Checking the change..."))
            self.assertTrue(d.progress.isVisible())
            self.assertEqual(d.progress.value(), 250)
            self.assertEqual((d.save_btn.isEnabled(), d.can_save(), d.save()), (False, False, False))
            self.assertIn("Please wait", d.message.text())
            self.assertIsNot(scan.calls[-1].thread, threading.main_thread())
            scan.calls[-1].release.set()
            self.settle(d)
            self.assertTrue(d.save_btn.isEnabled())
            self.assertTrue(self.shown_preview(d))
            for change in (lambda: d.seconds.setValue(1), lambda: d.minutes.setValue(1), lambda: d.hours.setValue(3), lambda: d.later_btn.setChecked(True)):
                number = len(scan.calls)
                change()
                self.assertFalse(d.save_btn.isEnabled(), "at once, not only when the wait is over")
                self.assertFalse(self.shown_preview(d), "no preview of other values stays on screen")
                self.assertNotIn("with the change " + fix.NO_PROBLEM, self.check_text(d))
                self.assertFalse(d.save())
                self.wait(lambda: len(scan.calls) > number and scan.calls[-1].started.is_set(), "the next reading")
                scan.calls[-1].release.set()
                self.settle(d)
                self.assertTrue(d.save_btn.isEnabled())
                self.assertEqual(scan.calls[-1].preview[0].shift_s, d.shift_s())

        def test_an_older_reading_is_given_up_and_never_used(self):
            scan = Held()
            d = self.dialog(self.info, scan=scan)
            d.reason_edit.setText("why")
            d.hours.setValue(1)
            self.wait(lambda: scan.calls and scan.calls[0].started.is_set(), "the first reading")
            d.hours.setValue(2)
            self.wait(lambda: scan.calls[0].ended.is_set(), "the first reading to stop")
            self.assertTrue(scan.calls[0].stopped)
            self.wait(lambda: len(scan.calls) == 2 and scan.calls[1].started.is_set(), "the second reading")
            self.assertFalse(d.save_btn.isEnabled())
            scan.calls[1].release.set()
            self.settle(d)
            self.assertEqual([c.preview[0].shift_s for c in scan.calls], [3600, 7200])
            self.assertEqual(d.new_timeline.participant.walk.start_s, self.info.participants[0].walk.start_s + 7200)
            self.assertTrue(d.save_btn.isEnabled())

        def test_an_older_reading_that_ends_after_all_changes_nothing(self):
            scan = Held()
            d = self.dialog(self.info, scan=scan)
            d.hours.setValue(1)
            self.wait(lambda: scan.calls and scan.calls[0].started.is_set(), "the first reading")
            old = d._preview_run
            d.hours.setValue(2)
            d._preview_done(old, ("gps", "P01", D1, 3600, 0), self.info)         # as if its result had been on the way
            self.assertFalse(self.shown_preview(d))
            self.assertFalse(d.can_save())

        def test_the_reading_starts_only_when_the_boxes_stop_changing(self):
            scan = Recorded()
            d = self.dialog(self.info, scan=scan, debounce_ms=1000)     # long, so that a busy PC does not let it run out between two changes
            for value in (1, 2, 3, 4, 5):
                d.minutes.setValue(value)
                idle(10)
            self.assertEqual((scan.previews, d.busy), ([], True))
            self.settle(d)
            self.assertEqual([(len(p), p[0].shift_s) for p in scan.previews], [(1, 300)])

        def test_the_wait_is_about_400_milliseconds(self):
            d = self.dialog(self.info, debounce_ms=None)
            self.assertEqual((d._timer.interval(), d._timer.isSingleShot()), (400, True))

        def test_the_change_that_is_looked_at(self):
            scan = Recorded()
            d = self.dialog(self.info, scan=scan)
            self.put(d, 90)
            self.settle(d)
            ((looked,),) = scan.previews
            self.assertEqual((looked.source, looked.day, looked.pid, looked.shift_s, looked.removed_utc), ("gps", D1, "P01", 90, None))
            self.assertRegex(looked.made_utc, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

        def test_going_back_to_the_values_just_looked_at_needs_no_second_reading(self):
            scan = Recorded()
            d = self.dialog(self.info, scan=scan, debounce_ms=100)
            d.reason_edit.setText("why")
            d.minutes.setValue(5)
            self.settle(d)
            d.minutes.setValue(6)
            self.assertFalse(d.save_btn.isEnabled())
            d.minutes.setValue(5)
            self.assertTrue(d.save_btn.isEnabled())
            self.assertTrue(self.shown_preview(d))
            self.assertFalse(d.busy)
            self.assertEqual(len(scan.previews), 1)

        def test_a_shift_of_nothing_is_never_read_or_saved(self):
            scan = Recorded()
            d = self.dialog(self.info, scan=scan)
            d.reason_edit.setText("why")
            d.minutes.setValue(5)
            self.settle(d)
            d.minutes.setValue(0)
            self.assertFalse(d.busy)
            self.assertFalse(d.save_btn.isEnabled())
            self.assertFalse(self.shown_preview(d))
            d.earlier_btn.setChecked(True)
            self.settle(d)
            self.assertEqual((len(scan.previews), d.save()), (1, False))

        def test_choosing_another_device_empties_the_boxes(self):
            scan = Held()
            d = self.dialog(self.info, scan=scan, add=lambda *_a: self.fail("nothing may be saved"))
            d.reason_edit.setText("why")
            d.suggest_btn.click()
            self.wait(lambda: scan.calls and scan.calls[0].started.is_set(), "the reading")
            d.device_buttons["air"].click()
            self.assertEqual((d.device(), d.shift_s(), d.save_btn.isEnabled(), d.busy), ("air", 0, False, False))
            self.assertEqual(d.reason_edit.text(), "why")
            self.wait(lambda: scan.calls[0].ended.is_set(), "the reading to stop")
            self.assertTrue(scan.calls[0].stopped)
            d.device_buttons["gps"].click()
            self.assertEqual(d.shift_s(), 0)

        def test_a_preview_that_fails_is_said_and_nothing_can_be_saved(self):
            fail = [True]

            def scan(folder, progress=None, cancelled=None, preview=()):
                if fail[0]:
                    raise StudyError("The study folder was not found.")
                return study_scan.scan_study(folder, preview=preview)

            d = self.dialog(self.info, scan=scan)
            d.reason_edit.setText("why")
            d.minutes.setValue(5)
            self.settle(d)
            self.assertFalse(d.save_btn.isEnabled())
            self.assertEqual(d.waiting_label.text(), "The change could not be checked.")
            self.assertFalse(d.progress.isVisible())
            self.assertIn("The study folder was not found.", self.check_text(d))
            self.assertEqual(d.message.text(), "The change cannot be saved, because it could not be checked.")
            fail[0] = False
            d.minutes.setValue(6)
            self.settle(d)
            self.assertTrue(d.save_btn.isEnabled())
            self.assertNotIn("not found", self.check_text(d))

        def test_an_unforeseen_error_of_the_preview_is_said(self):
            def scan(folder, progress=None, cancelled=None, preview=()):
                raise ValueError("secret detail")

            d = self.dialog(self.info, scan=scan)
            d.minutes.setValue(5)
            self.settle(d)
            self.assertIn("unexpected error (ValueError)", self.check_text(d))
            self.assertNotIn("secret", self.check_text(d))
            self.assertFalse(d.can_save())

        def test_a_participant_who_vanished_cannot_be_saved(self):
            def scan(folder, progress=None, cancelled=None, preview=()):
                info = study_scan.scan_study(folder, preview=preview)
                info.participants = info.participants[1:]
                return info

            d = self.dialog(self.info, scan=scan)
            d.reason_edit.setText("why")
            d.minutes.setValue(5)
            self.settle(d)
            self.assertFalse(d.save_btn.isEnabled())
            self.assertIn(fix.GONE, self.check_text(d))

    # -------------------------------------------------------------------------------------------------------------------------- when something goes wrong
    class Failures(QtCase):
        def setUp(self):
            super().setUp()
            self.late_gps()

        def test_an_error_while_saving_is_said_and_nothing_else_happens(self):
            for error, words in ((StudyError("The correction could not be saved. Nothing was changed."), "[!] The correction could not be saved."),
                                 (OSError("D:/secret"), "unexpected error (OSError)")):
                asked: list = []
                scan = Recorded()

                def add(*args, _error=error):
                    asked.append(args)
                    raise _error

                d = self.dialog(scan=scan, add=add)
                self.ready(d, -7200, "why")
                before = ss.snapshot(self.tmp)
                d.save_btn.click()
                self.assertEqual(asked, [(d.info.root, "gps", D1, "P01", -7200, "why")])
                self.assertIn(words, d.message.text())
                self.assertNotIn("secret", d.message.text())
                self.assertEqual((self.changes, d.busy, d.shift_s(), d.reason_edit.text()), ([], False, -7200, "why"))
                self.assertEqual(len(scan.previews), 1)
                self.assertTrue(d.save_btn.isEnabled() and self.shown_preview(d))
                self.assertEqual(ss.snapshot(self.tmp), before)

        def test_a_broken_file_of_changes_is_left_as_it_is(self):
            d = self.dialog()
            self.ready(d, -7200, "why")
            path = self.root / "_gazewake" / "corrections.json"
            path.write_bytes(b"{ broken")
            d.save_btn.click()
            self.assertIn("left untouched", d.message.text())
            self.assertEqual((path.read_bytes(), self.changes), (b"{ broken", []))

        def test_a_change_that_was_taken_back_elsewhere_meanwhile(self):
            made = study_corrections.add(self.root, "gps", D1, "P01", -7200, "why")
            d = self.dialog(confirm=lambda *_a: True)
            study_corrections.remove(self.root, made.id)
            before = ss.snapshot(self.tmp)
            d.take_back_buttons[0].click()
            self.assertEqual(d.message.text(), "[!] This correction was already taken back.")
            self.assertEqual((self.changes, d.busy, ss.snapshot(self.tmp)), ([], False, before))

        def test_an_unforeseen_error_while_taking_back(self):
            study_corrections.add(self.root, "gps", D1, "P01", -7200, "why")

            def remove(*_args):
                raise RuntimeError("secret")

            d = self.dialog(confirm=lambda *_a: True, remove=remove)
            d.take_back_buttons[0].click()
            self.assertIn("could not be taken back because of an unexpected error (RuntimeError)", d.message.text())
            self.assertEqual(self.changes, [])

        def test_the_study_cannot_be_read_after_saving(self):
            def scan(folder, progress=None, cancelled=None, preview=()):
                if not preview:
                    raise StudyError("The study folder was not found.")
                return study_scan.scan_study(folder, preview=preview)

            d = self.dialog(scan=scan)
            self.ready(d, -7200, "why")
            d.save_btn.click()
            self.settle(d)
            self.assertEqual(self.changes, [1])
            self.assertEqual(len(study_corrections.load(self.root)), 1)
            self.assertEqual(d.message.text(), "[!] Your change was saved, but the study folder could not be read again. The study folder was not found. Close "
                             "this window and open the study folder again.")
            self.assertEqual([w.isEnabled() for w in (d.device_box, d.changes_box, d.new_box, d.save_btn, d.close_btn)], [False] * 4 + [True])
            self.put(d, 60)
            d.reason_edit.setText("again")
            self.settle(d)
            self.assertEqual((d.save(), len(study_corrections.load(self.root))), (False, 1))
            self.assertEqual(d.waiting_label.text(), "No preview.")
            d.close_btn.click()
            self.assertFalse(d.isVisible())

        def test_nothing_can_be_pressed_until_the_new_reading_has_arrived(self):
            study_corrections.add(self.root, "wrist", D1, "P01", 60, "band")
            study_corrections.add(self.root, "gps", D1, "P01", -3600, "half")
            scan = Held(hold=lambda preview: not preview)
            d = self.dialog(scan=scan, confirm=lambda *_a: True)
            d.device_buttons["gps"].click()
            self.ready(d, -3600, "why")
            d.save_btn.click()
            self.wait(lambda: scan.calls[-1].started.is_set() and not scan.calls[-1].preview, "the new reading")
            button = d.take_back_buttons[0]
            self.assertEqual([w.isEnabled() for w in (d.device_box, d.changes_box, d.new_box, d.save_btn, button, d.close_btn)], [False] * 5 + [True])
            self.assertTrue(d.busy)
            self.assertTrue(d.message.text().startswith("Saved:") and d.message.text().endswith("Reading the study folder again..."))
            self.assertTrue(d.waiting_label.text().startswith("Reading the study folder again..."))
            self.assertEqual((d.save(), d.take_back(d.info.corrections[0])), (False, False))
            self.assertEqual(len(study_corrections.load(self.root)), 3)
            scan.calls[-1].release.set()
            self.settle(d)
            self.assertEqual([w.isEnabled() for w in (d.device_box, d.changes_box, d.new_box)], [True] * 3)
            self.assertEqual(len(d.take_back_buttons), 2)
            self.assertEqual(d.device(), "gps")

        def test_other_windows_are_told_only_after_the_dialog_is_locked(self):
            seen: list = []
            d = self.dialog()
            d.changed.connect(lambda: seen.append((d.can_save(), d.busy, d.save_btn.isEnabled(), len(study_corrections.load(self.root)))))
            self.ready(d, -7200)
            d.save_btn.click()
            self.assertEqual(seen, [(False, True, False, 1)])
            self.settle(d)

    # -------------------------------------------------------------------------------------------------------------------------- the question
    class TheQuestion(QtCase):
        def ask(self, press: str):
            seen: dict = {}

            def answer():
                box = next((w for w in QApplication.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()), None)
                if box is None:
                    QTimer.singleShot(5, answer)
                    return
                seen["text"], seen["format"] = box.text(), box.textFormat()
                seen["buttons"] = sorted(b.text() for b in box.buttons())
                seen["default"] = box.defaultButton().text()
                if press == "Escape":
                    QTest.keyClick(box, Qt.Key.Key_Escape)
                else:
                    next(b for b in box.buttons() if b.text() == press).click()

            parent = QWidget()
            self.keep.append(parent)
            QTimer.singleShot(0, answer)
            result = fix._ask_take_back(parent, "Take back this change?", "Reason: <i>x</i>")
            return result, seen

        def test_keeping_is_what_enter_and_escape_do(self):
            for press, expected in (("Escape", False), ("Keep it", False), ("Take back", True)):
                result, seen = self.ask(press)
                self.assertEqual(result, expected, press)
                self.assertEqual(seen, {"text": "Take back this change?\n\nReason: <i>x</i>", "format": Qt.TextFormat.PlainText,
                                        "buttons": ["Keep it", "Take back"], "default": "Keep it"})

    # -------------------------------------------------------------------------------------------------------------------------- the keyboard
    class Keyboard(QtCase):
        def setUp(self):
            super().setUp()
            self.late_gps()

        def test_enter_in_a_box_saves_nothing_and_closes_nothing(self):
            d = self.dialog(add=lambda *_a: self.fail("Enter saved"))
            self.ready(d, -7200)
            for widget in (d.reason_edit, d.hours, d.seconds, d.earlier_btn, d.device_buttons["gps"], d.check_view, d.now_timeline, d):
                widget.setFocus()
                for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    QTest.keyClick(widget, key)
                self.assertTrue(d.isVisible(), widget)
            self.assertEqual(self.changes, [])

        def test_enter_and_space_press_the_button_that_has_the_focus_once(self):
            for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                saved: list = []
                d = self.dialog(add=lambda *args: saved.append(args))
                self.ready(d, -7200)
                d.suggest_btn.setFocus()
                d.save_btn.setFocus()
                QTest.keyClick(d.save_btn, key)
                self.assertEqual(len(saved), 1, key)
                QApplication.sendEvent(d.close_btn, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r", True))
                self.assertTrue(d.isVisible(), "a key that is held down presses nothing more")
                self.settle(d)

        def test_no_button_is_the_default_one(self):
            study_corrections.add(self.root, "gps", D1, "P01", -60, "why")
            d = self.dialog()
            for button in [d.save_btn, d.close_btn, d.suggest_btn, *d.take_back_buttons]:
                self.assertFalse(button.autoDefault() or button.isDefault(), button.text())

        def test_escape_closes(self):
            d = self.dialog()
            d.reason_edit.setFocus()
            QTest.keyClick(d.reason_edit, Qt.Key.Key_Escape)
            self.assertFalse(d.isVisible())

        def test_tab_reaches_everything_in_reading_order(self):
            study_corrections.add(self.root, "gps", D1, "P01", -3600, "why")
            d = self.dialog()
            self.ready(d, -3600)
            d.activateWindow()
            d.device_buttons["gps"].setFocus()
            pump()
            met = [d.focusWidget()]
            for _ in range(30):
                QTest.keyClick(d.focusWidget(), Qt.Key.Key_Tab)
                if d.focusWidget() in met:
                    break
                met.append(d.focusWidget())
            wanted = [d.take_back_buttons[0], d.later_btn, d.hours, d.minutes, d.seconds, d.reason_edit, d.save_btn, d.close_btn, d.now_timeline,
                      d.new_timeline, d.check_view]
            places = [met.index(w) if w in met else -1 for w in wanted]
            self.assertNotIn(-1, places, [type(w).__name__ for w in met])
            self.assertEqual(places, sorted(places))

        def test_keys_pressed_here_never_reach_a_shortcut_of_the_viewer(self):
            other = QWidget()
            self.keep.append(other)
            heard: list = []
            for keys in ("A", "Space", "Delete"):
                shortcut = QShortcut(QKeySequence(keys), other)
                shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
                shortcut.activated.connect(lambda k=keys: heard.append(k))
            other.show()
            d = self.dialog()
            d.activateWindow()
            pump()
            for widget in (d.hours, d.device_buttons["gps"], d.close_btn, d.now_timeline, d.reason_edit):
                ev = QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a")
                ev.ignore()
                QApplication.sendEvent(widget, ev)
                self.assertTrue(ev.isAccepted(), widget)
                widget.setFocus()
                QTest.keyClick(widget, Qt.Key.Key_Delete)
                QTest.keyClick(widget, Qt.Key.Key_A)
            self.assertEqual(heard, [])
            other.activateWindow()
            other.setFocus()
            pump()
            QTest.keyClick(other, Qt.Key.Key_A)
            self.assertEqual(heard, ["A"], "the shortcut itself works")

    # -------------------------------------------------------------------------------------------------------------------------- closing
    class Closing(QtCase):
        def setUp(self):
            super().setUp()
            self.late_gps()
            self.info = self.read()

        def held_preview(self, scan):
            d = self.dialog(self.info, scan=scan)
            d.reason_edit.setText("why")
            d.minutes.setValue(5)
            self.wait(lambda: scan.calls and scan.calls[-1].started.is_set(), "the reading")
            return d

        def assert_stopped(self, d, scan):
            call = scan.calls[-1]
            self.assertTrue(call.ended.is_set(), "closing waited for the worker")
            self.assertTrue(call.stopped)
            self.assertTrue(all(not run.is_running for run in d._runs))
            shown = (d.waiting_label.text(), d.message.text())
            idle(30)
            self.assertEqual((d.waiting_label.text(), d.message.text()), shown, "nothing is reported any more")
            self.assertEqual((d.busy, d.can_save(), self.shown_preview(d), len(scan.calls)), (False, False, False, 1))
            self.assertFalse(d.isVisible())

        def test_every_way_of_closing_stops_the_reading_and_waits_for_it(self):
            ways = {"button": lambda d: d.close_btn.click(), "window": lambda d: d.close(), "escape": lambda d: QTest.keyClick(d, Qt.Key.Key_Escape),
                    "reject": lambda d: d.reject(), "accept": lambda d: d.accept(), "done": lambda d: d.done(0)}
            for name, way in ways.items():
                with self.subTest(name):
                    scan = Held()
                    d = self.held_preview(scan)
                    way(d)
                    self.assert_stopped(d, scan)

        def test_closing_during_the_reading_after_a_change(self):
            scan = Held(hold=lambda preview: not preview)
            d = self.dialog(self.info, scan=scan)
            self.ready(d, -7200)
            d.save_btn.click()
            self.wait(lambda: len(scan.calls) == 2 and scan.calls[1].started.is_set(), "the new reading")
            d.reject()
            self.assertTrue(scan.calls[1].ended.is_set() and scan.calls[1].stopped)
            idle(30)
            self.assertEqual((d.busy, d.info, len(study_corrections.load(self.root))), (False, self.info, 1))

        def test_closing_before_the_reading_starts(self):
            scan = Recorded()
            d = self.dialog(self.info, scan=scan, debounce_ms=50)
            d.minutes.setValue(5)
            d.reject()
            idle(120)
            self.assertEqual((scan.previews, d.busy), ([], False))

        def test_a_slot_that_closes_the_dialog_when_it_is_told_of_the_change(self):
            scan = Held(hold=lambda preview: not preview)
            d = self.dialog(self.info, scan=scan)
            d.changed.connect(d.accept)
            self.ready(d, -7200)
            d.save_btn.click()
            self.assertFalse(d.isVisible())
            self.assertTrue(all(not run.is_running for run in d._runs))
            self.assertFalse(d.busy)

        def test_a_dialog_that_was_never_shown_and_deleting_after_closing(self):
            p = self.info.participants[0]
            d = fix.FixTimeDialog(self.info, p, thememgr=self.themes)
            d.close()
            d.deleteLater()
            scan = Held()
            d = fix.FixTimeDialog(self.info, p, thememgr=self.themes, scan=scan, debounce_ms=1)
            d.show()
            d.minutes.setValue(5)
            self.wait(lambda: scan.calls and scan.calls[0].started.is_set(), "the reading")
            d.close()
            d.deleteLater()
            pump()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.themes.set_choice("dark")
            idle(30)

        def test_shutdown_says_when_a_worker_does_not_stop_in_time(self):
            release = threading.Event()

            def stubborn(folder, progress=None, cancelled=None, preview=()):
                release.wait(30)
                return self.info

            d = self.dialog(self.info, scan=stubborn)
            d.minutes.setValue(5)
            self.wait(lambda: d._preview_run is not None, "the reading")
            self.assertFalse(d.shutdown(0.05))
            release.set()
            self.assertTrue(d.shutdown())
            pump()
            self.assertFalse(self.shown_preview(d))

    # -------------------------------------------------------------------------------------------------------------------------- the screen
    class Layout(QtCase):
        def controls(self, d) -> list:
            return [d.heading, d.intro, *[b for b in d.device_buttons.values() if b.isVisibleTo(d)], d.eye_label, *d.change_labels, *d.take_back_buttons,
                    d.later_btn, d.earlier_btn, d.hours, d.minutes, d.seconds, d.air_note, d.suggest_btn, d.reason_edit, d.message, d.save_btn, d.close_btn,
                    d.now_label, d.now_timeline, d.new_label, d.preview_stack, d.check_view]

        def full(self):
            """The tallest usual state: the air file chosen, a change in force, a suggestion, a preview."""
            self.build([ss.Day(ss.DAY1, [ss.Person("P01", "10:00"), ss.Person("P02", "13:30")], air_clock_error_s=7200)])
            study_corrections.add(self.root, "air", D1, None, -60, "A first small step")
            d = self.dialog()
            self.assertEqual(d.device(), "air")
            self.ready(d, -7140)
            return d

        def rect_in(self, d, widget) -> QRect:
            return QRect(widget.mapTo(d, QPoint(0, 0)), widget.size())

        def assert_nothing_scrolls(self, d, state: str):
            for _ in range(5):
                pump()
            self.assertEqual((d.width(), d.height()), (890, 600), state)
            for area in (d.left_area, d.right_area):
                self.assertEqual((area.verticalScrollBar().maximum(), area.horizontalScrollBar().maximum()), (0, 0), state)
            for w in (d.reason_edit, d.save_btn, d.close_btn, d.now_timeline, d.preview_stack, d.check_view):
                self.assertEqual(w.visibleRegion().boundingRect().size(), w.size(), f"{state}: {type(w).__name__}")

        def test_nothing_scrolls_at_890_by_600_in_any_state(self):
            self.late_gps()
            scan = Held()
            d = self.dialog(scan=scan, confirm=lambda *_a: True)
            d.resize(890, 600)
            self.assert_nothing_scrolls(d, "opened")
            self.assertIn("less than 1 minute", self.check_text(d), "long findings scroll inside their own box")
            d.suggest_btn.click()
            self.wait(lambda: scan.calls and scan.calls[-1].started.is_set(), "the reading")
            self.wait(lambda: "GPS track" in d.waiting_label.text(), "the progress")
            self.assert_nothing_scrolls(d, "being checked")
            scan.calls[-1].release.set()
            self.settle(d)
            d.reason_edit.setText("The phone was set to another time zone")
            self.assert_nothing_scrolls(d, "preview")
            d.save_btn.click()
            self.wait(lambda: scan.calls[-1].started.is_set() and not scan.calls[-1].preview, "the new reading")
            self.assert_nothing_scrolls(d, "reading again")
            scan.calls[-1].release.set()
            self.settle(d)
            self.assert_nothing_scrolls(d, "saved")

        def test_everything_is_there_at_890_by_600(self):
            d = self.full()
            d.resize(890, 600)
            for _ in range(5):
                pump()
            self.assertEqual((d.width(), d.height()), (890, 600))
            self.assertLessEqual((d.minimumSizeHint().width(), d.minimumSizeHint().height()), (890, 600))
            self.assertLessEqual(d.minimumWidth(), 890)
            self.assertLessEqual(d.minimumHeight(), 600)
            for area in (d.left_area, d.right_area):
                self.assertEqual((area.verticalScrollBar().maximum(), area.horizontalScrollBar().maximum()), (0, 0))
                self.assertLessEqual(area.widget().minimumSizeHint().width(), area.viewport().width(), "nothing is cut at the side")
            shown = [w for w in self.controls(d) if w.isVisible()]
            self.assertGreater(len(shown), 20)
            for w in shown:
                r = self.rect_in(d, w)
                self.assertTrue(d.rect().contains(r), f"{type(w).__name__} {getattr(w, 'text', lambda: '')()}: {r}")
                self.assertEqual(w.visibleRegion().boundingRect().size(), w.size(), f"cut off: {type(w).__name__} {r}")
                if isinstance(w, QLabel) and w.wordWrap() and w.text():
                    self.assertGreaterEqual(w.height(), w.heightForWidth(w.width()), w.text())
                if isinstance(w, QAbstractButton):
                    self.assertGreaterEqual(w.width(), w.sizeHint().width(), w.text())
                    self.assertGreaterEqual(w.height(), w.sizeHint().height() - 4, w.text())
            for t in (d.now_timeline, d.new_timeline):
                self.assertGreaterEqual(t.height(), t.minimumSizeHint().height())
            self.assertGreaterEqual(d.check_view.height(), 70)
            boxes = [self.rect_in(d, w) for w in (d.later_btn, d.hours, d.suggest_btn, d.reason_edit, d.save_btn)]
            for a, b in zip(boxes, boxes[1:]):
                self.assertFalse(a.intersects(b), (a, b))

        def test_a_small_laptop_screen_scrolls_and_keeps_the_buttons(self):
            d = self.full()
            d.resize(860, 400)
            for _ in range(5):
                pump()
            self.assertEqual((d.width(), d.height()), (860, 400))
            for w in (d.save_btn, d.close_btn, d.message):
                self.assertEqual(w.visibleRegion().boundingRect().size(), w.size())
            self.assertGreater(d.left_area.verticalScrollBar().maximum(), 0)
            d.reason_edit.setFocus()
            d.left_area.ensureWidgetVisible(d.reason_edit)
            pump()
            self.assertFalse(d.reason_edit.visibleRegion().isEmpty())

        def test_the_dialog_fits_the_screen_it_opens_on(self):
            self.build()
            for screen, widest, highest in (("2560x1440", 1120, 720), ("1366x768@1.5", 911, 472), ("1024x600", 1024, 560)):
                with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": screen}):
                    info = self.read()
                    d = fix.FixTimeDialog(info, info.participants[0], thememgr=self.themes)
                    self.keep.append(d)
                    self.assertLessEqual(d.width(), widest, screen)
                    self.assertLessEqual(d.height(), highest, screen)

        def test_a_very_long_reason_never_widens_the_window(self):
            self.build()
            study_corrections.add(self.root, "gps", D1, "P01", -60, "x" * 500)
            d = self.dialog()
            d.resize(890, 600)
            pump()
            self.assertEqual((d.width(), d.left_area.horizontalScrollBar().maximum()), (890, 0))
            self.assertEqual(d.take_back_buttons[0].visibleRegion().boundingRect().size(), d.take_back_buttons[0].size())

        def test_both_themes(self):
            self.late_gps()
            d = self.dialog()
            light = d.check_view.toHtml()
            self.themes.set_choice("dark")
            pump()
            self.assertNotEqual(d.check_view.toHtml(), light)
            self.assertIn(theme.DARK.panel, d.styleSheet())
            self.assertIn("QPushButton[primary=\"true\"]:disabled", d.styleSheet(), "a button that cannot be pressed does not look as if it could")
            self.assertFalse(d.grab().isNull())

    # -------------------------------------------------------------------------------------------------------------------------- the words
    class WhatThePersonSees(QtCase):
        def test_the_timelines_offer_no_shift_of_the_eye_tracker(self):
            self.late_gps()
            d = self.dialog()
            self.assertTrue([f for f in d.participant.findings if f.source == "eye" and f.suggestion_s], "the data check does suggest one")
            ghosts = {source for source, _shift, _spans in d.now_timeline.ghosts}
            self.assertNotIn("eye", ghosts, "it cannot be moved here, so no striped bar offers it")
            self.assertIn("gps", ghosts, "the suggestion for the GPS track stays")
            self.ready(d, -3600)                                      # half of the way: the data check still sees an hour
            self.assertTrue(self.shown_preview(d))
            ghosts = {source for source, _shift, _spans in d.new_timeline.ghosts}
            self.assertNotIn("eye", ghosts)
            self.assertIn("gps", ghosts)
            self.assertIn("Eye tracker:", self.check_text(d), "what the data check says is not cut")
            self.assertTrue([f for f in d.participant.findings if f.source == "eye" and f.suggestion_s], "the participant itself is not changed")

        def test_the_reason_box_comes_into_view_when_the_reason_is_what_is_missing(self):
            self.late_gps()
            for shift, number in ((-3600, "first"), (-60, "second"), (60, "third")):
                study_corrections.add(self.root, "gps", D1, "P01", shift, f"the {number} made-up reason, long enough to need a few lines in the list of changes")
            d = self.dialog()
            d.device_buttons["gps"].setChecked(True)
            d.resize(890, 600)
            pump()
            area = d.left_area.viewport()

            def inside() -> bool:
                top = d.reason_edit.mapTo(area, QPoint(0, 0)).y()
                return top >= 0 and top + d.reason_edit.height() <= area.height()
            self.assertFalse(inside(), "three changes push it below the edge")
            self.put(d, -3600)
            self.settle(d)
            self.assertEqual(d.message.text(), "To save, write a short reason.")
            self.assertTrue(inside())
            top = d.seconds.mapTo(area, QPoint(0, 0)).y()
            self.assertTrue(0 <= top < area.height(), "the boxes stay in view")

        def test_a_suggestion_to_move_later_ticks_later(self):
            built = self.build([ss.Day(ss.DAY1, [ss.Person("P01", "10:00", gps_shift_s=-3600), ss.Person("P02", "13:30")])])
            d = self.dialog()                                         # the phone wrote times one hour too early
            self.assertEqual((d.device(), d.suggest_btn.text()), ("gps", "Use the suggested shift (+1 h)"))
            d.earlier_btn.setChecked(True)                            # the button also turns the choice round
            d.suggest_btn.click()
            self.assertEqual((d.later_btn.isChecked(), d.hours.value(), d.minutes.value(), d.seconds.value(), d.shift_s()), (True, 1, 0, 0, 3600))
            self.settle(d)
            self.assertEqual(d.new_timeline.participant.walk.start_s, built.person("P01").start_s)

        def test_a_question_whose_window_goes_away_takes_nothing_back(self):
            parent = QWidget()
            parent.show()
            QTimer.singleShot(0, parent.deleteLater)                  # as when the program closes the windows while the question is on the screen

            def give_up():                                            # only so that a failing test cannot wait for ever
                for widget in QApplication.topLevelWidgets():
                    if isinstance(widget, QMessageBox) and widget.isVisible():
                        widget.reject()
            safety = QTimer()
            safety.setSingleShot(True)
            safety.timeout.connect(give_up)
            safety.start(10_000)
            try:
                self.assertFalse(fix._ask_take_back(parent, "Take back this change?", "made up"))
            finally:
                safety.stop()

    class Words(QtCase):
        def texts(self, d) -> list:
            found = [d.windowTitle()]
            for w in d.findChildren(QWidget):
                if isinstance(w, (QLabel, QAbstractButton)):
                    found += [w.text(), w.toolTip()]
                if isinstance(w, QLineEdit):
                    found += [w.placeholderText(), w.toolTip()]
                found.append(w.accessibleName())
            found.append(self.check_text(d))
            return [t for t in found if t]

        def test_every_text_is_plain(self):
            self.late_gps()
            study_corrections.add(self.root, "gps", D1, "P01", -60, "why")
            d = self.dialog(confirm=lambda *_a: True)
            texts = self.texts(d)
            d.suggest_btn.click()
            texts += self.texts(d)
            d.reason_edit.setText("why")
            self.settle(d)
            texts += self.texts(d)
            d.take_back_buttons[0].click()
            texts += self.texts(d)
            self.settle(d)
            texts += self.texts(d)
            self.assertGreater(len(set(texts)), 30)
            for text in texts:
                self.assertTrue(text.isascii(), text)
                for jargon in ("UTC", "offset", "JSON", "timestamp", "None", "Traceback", "orrection", "epoch", "thread", "scan"):
                    self.assertNotIn(jargon, text, text)


if __name__ == "__main__":
    unittest.main(verbosity=1)
