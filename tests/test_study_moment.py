"""The button "Compare values..." of the study window and "Show this moment in the video" of the window that it opens (study_window.py, study_jobs.py): the
work in the background, when the numbers shown are marked as old or the window is closed, and the way from a minute to the right place of the right video.

The tests without Qt use a made-up study on disk (tests/study_synthetic.py) and the real data layer. Most window tests use the hand-made study of
tests/test_study_window.py with stand-ins for the reading, the preparation and the viewer; the last ones use the real reading, the real preparation, the real
"Compare values" window and the real viewer with made-up recordings. Everything is made up (days in 2031), and Qt runs offscreen only. The expected times are
worked out by hand from the rules by which the made-up files are written, not taken from the code under test.
Run (default Python: the tests without Qt):               python -I -B -X utf8 tests/test_study_moment.py
Run (the virtual environment of the desktop app, all):    <venv>/Scripts/python.exe -I -B -X utf8 tests/test_study_moment.py
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_study_window as base  # noqa: E402  (sets up the paths and the offscreen platform)
from gazewake import timeutil  # noqa: E402
from gazewake_qt import study_corrections, study_db, study_jobs, study_scan, study_table  # noqa: E402
from gazewake_qt.study_model import StudyError, StudyTable, TableParticipant  # noqa: E402

setUpModule, tearDownModule = base.setUpModule, base.tearDownModule
ss, synthetic = base.ss, base.synthetic
NS = 1_000_000_000
D1, SUMMER, WINTER = base.D1, base.SUMMER, base.WINTER
at = base.at
P01 = "P01 - 3 Jun 2031"
OPEN = f"{P01} is open in the viewer window."
# the made-up viewer of the stand-in tests: the recording of P01 of test_study_window, 09:44:30 to 10:01:00
BEGIN_S = at(SUMMER, 9, 44, 30)
LENGTH_MS = 990_000.0


def made_up_row(pid: str, day: str, minute_s: int, i: int, offset: int) -> dict:
    row = {c.name: None for c in study_table.COLUMNS}
    row.update(participant=pid, date=day, phase="walk", time_utc=timeutil.ns_to_iso(minute_s * NS, precision="s"),
               time_local=timeutil.ns_to_iso((minute_s + offset * 3600) * NS, precision="s")[:-1] + f"+0{offset}:00", gps_speed_ms=1.0 + i / 10,
               emp_hr_clean=90.0 + i, emp_steps=100.0 - i)
    return row


def walk_table(people=(("P01", SUMMER, (9, 45), 2), ("P02", SUMMER, (14, 0), 2), ("P03", WINTER, (11, 0), 1))) -> StudyTable:
    """Twelve minutes of walk for each (number, day, start of the walk, hours that Vienna is ahead of UTC)."""
    rows, participants = [], []
    for pid, day, (hour, minute), offset in people:
        participants.append(TableParticipant(pid, day))
        rows += [made_up_row(pid, day, at(day, hour, minute, offset=offset) + 60 * i, i, offset) for i in range(12)]
    return StudyTable(list(study_table.COLUMNS), rows, participants)


class SourceRules(unittest.TestCase):
    def test_the_files_are_ascii_with_lf_line_ends_and_small(self):
        for rel in ("gazewake_qt/study_window.py", "gazewake_qt/study_jobs.py", "tests/test_study_moment.py", "tests/test_study_window.py"):
            raw = (base.ROOT / rel).read_bytes()
            self.assertNotIn(b"\r", raw, rel)
            raw.decode("ascii")
            self.assertLess(len(raw), 200_000, rel)


# ------------------------------------------------------------------------------------------------------------------------------ without Qt
class Places(unittest.TestCase):
    """Where a minute lies in a recording, and what is said about it."""

    def test_the_time_in_the_video_is_the_minute_less_the_start_of_the_recording(self):
        late = 1_900_000_000 * NS + 250_000_000                          # a quarter of a second after a whole second
        for after, expected in ((1, (750.0, "inside")), (90, (89_750.0, "inside")), (200, (199_750.0, "inside"))):
            self.assertEqual(study_jobs.place_in_video(1_900_000_000 + after, late, 200_000.0), expected, after)
        self.assertEqual(study_jobs.place_in_video(1_900_000_060, 1_900_000_000 * NS, 200_000.0), (60_000.0, "inside"))
        self.assertEqual(study_jobs.place_in_video(1_900_000_000, 1_900_000_000 * NS, 200_000.0), (0.0, "inside"), "the very start")

    def test_a_minute_beside_the_recording_is_held_at_its_ends(self):
        start = 1_900_000_000 * NS
        for minute, expected in ((1_899_999_999, (0.0, "begins")), (1_899_999_941, (0.0, "begins")),      # the minute ends after the recording has begun
                                 (1_899_999_940, (0.0, "before")), (1_899_990_000, (0.0, "before")),      # it ends as the recording begins, or earlier
                                 (1_900_000_199, (199_000.0, "inside")), (1_900_000_200, (200_000.0, "after")), (1_900_009_000, (200_000.0, "after"))):
            self.assertEqual(study_jobs.place_in_video(minute, start, 200_000.0), expected, minute)
        self.assertEqual(study_jobs.OUTSIDE, ("before", "after"))

    def test_the_sentences_say_what_the_video_shows(self):
        say = lambda where: study_jobs.moment_sentence(where, "10:03", "10:00:30", "10:13:30", "2:30")      # noqa: E731
        self.assertEqual(say("inside"), "The video is at 2:30, where the minute 10:03 begins.")
        self.assertEqual(say("begins"), "The recording began at 10:00:30, during the minute 10:03, so the video shows its first picture.")
        self.assertEqual(say("before"), "The minute 10:03 is not in the video: the recording began only at 10:00:30. The video shows its first picture.")
        self.assertEqual(say("after"), "The minute 10:03 is not in the video: the recording had ended at 10:13:30. The video shows its last picture.")
        self.assertEqual(study_jobs.not_moved_sentence("10:03", "KeyError"), "The video could not be moved to the minute 10:03 (KeyError).")

    def test_a_sentence_to_look_at_marks_the_whole_once(self):
        mark = study_jobs.with_moment
        self.assertEqual(mark("Open.", "At 10:03."), "Open. At 10:03.")
        self.assertEqual(mark("Open.", "Not there.", "[?]"), "[?] Open. Not there.")
        self.assertEqual(mark("[!] Open, but.", "Not there.", "[?]"), "[!] Open, but. Not there.")
        self.assertEqual(mark("[?] Open, but.", "At 10:03."), "[?] Open, but. At 10:03.")


class Prepared(unittest.TestCase):
    """study_jobs.prepare_comparison with the real data layer on a made-up study."""

    def setUp(self):
        self.root = base.study_root("compare")
        self.built = base.short_study(self.root)
        self.info = study_scan.scan_study(str(self.root))

    def change(self):
        study_corrections.add(self.root, "gps", D1, "P01", 60, "made up")

    def refused(self, **kw) -> str:
        with self.assertRaises(StudyError) as caught:
            study_jobs.prepare_comparison(self.info, **kw)
        return str(caught.exception)

    def test_it_gives_the_table_of_the_study_database_the_viewer_s_names_and_the_stamp(self):
        files = base.outside_own_folder(ss.snapshot(self.root))
        said: list = []
        found = study_jobs.prepare_comparison(self.info, progress=lambda f, text: said.append((f, text)))
        path = study_db.database_path(str(self.root))
        self.assertEqual(found.table, study_db.load_table(path))
        self.assertEqual([p.pid for p in found.table.participants], ["P01", "P02"])
        self.assertEqual(found.names, study_db.track_names(path))
        self.assertIn("emp_hr_clean", found.names)
        self.assertEqual(found.stamp, study_db.fingerprint(self.info))
        self.assertEqual(found.stamp, study_jobs.data_stamp(self.info))
        fractions = [f for f, _ in said]
        self.assertEqual(fractions, sorted(fractions))
        self.assertTrue(0 <= fractions[0] and fractions[-1] <= 0.9, fractions)
        self.assertEqual(said[-1][1], "Reading the prepared table")
        self.assertEqual(base.outside_own_folder(ss.snapshot(self.root)), files, "the data files of the study are as they were")
        again = study_jobs.prepare_comparison(self.info)
        self.assertEqual((again.stamp, again.table), (found.stamp, found.table), "the database that is up to date is read again")

    def test_the_stamp_changes_with_the_files_and_the_changes_and_not_otherwise(self):
        before = study_jobs.data_stamp(self.info)
        self.assertEqual(study_jobs.data_stamp(study_scan.scan_study(str(self.root))), before, "a second reading of the same files")
        gpx = self.built.person("P01").gpx_path
        gpx.write_bytes(gpx.read_bytes() + b"\n")
        changed = study_jobs.data_stamp(self.info)
        self.assertNotEqual(changed, before)
        self.change()
        self.assertNotEqual(study_jobs.data_stamp(study_scan.scan_study(str(self.root))), changed)
        with mock.patch.object(study_db, "fingerprint", side_effect=OSError("made up")):
            self.assertIsNone(study_jobs.data_stamp(self.info))

    def test_a_change_saved_before_stops_it_before_anything_is_read(self):
        self.change()
        ensure = mock.Mock()
        self.assertEqual(self.refused(ensure=ensure), study_jobs.CHANGED_ELSEWHERE)
        ensure.assert_not_called()
        self.assertFalse(os.path.exists(study_db.database_path(str(self.root))))

    def test_a_change_saved_while_the_data_are_prepared_shows_nothing(self):
        def meanwhile(info, **kw):
            found = study_db.ensure_database(info, **kw)
            self.change()
            return found
        self.assertEqual(self.refused(ensure=meanwhile), study_jobs.CHANGED_ELSEWHERE)

    def test_a_preparation_that_fails_says_why_unless_a_change_was_saved_meanwhile(self):
        self.assertEqual(self.refused(ensure=mock.Mock(side_effect=StudyError("The drive is full."))), "The drive is full.")
        with self.assertRaises(KeyError):                                  # an error that nobody foresaw goes on to the job, which says it
            study_jobs.prepare_comparison(self.info, ensure=mock.Mock(side_effect=KeyError("x")))

        def fails(info, **kw):
            self.change()
            raise StudyError("The drive is full.")
        self.assertEqual(self.refused(ensure=fails), study_jobs.CHANGED_ELSEWHERE)

    def test_it_stops_when_it_is_cancelled(self):
        asked: list = []
        with self.assertRaises(study_scan.StudyCancelled):
            study_jobs.prepare_comparison(self.info, cancelled=lambda: asked.append(1) or True)
        self.assertTrue(asked)

        def ensured_then_cancelled(info, **kw):
            found = study_db.ensure_database(info)
            asked.clear()
            return found
        with self.assertRaises(study_scan.StudyCancelled):                  # also after the database is there, before the table is read
            study_jobs.prepare_comparison(self.info, cancelled=lambda: not asked, ensure=ensured_then_cancelled)


# ------------------------------------------------------------------------------------------------------------------------------ the window
if base.HAVE_QT:
    import shiboken6
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QDialog

    from gazewake_qt import study_window as sw
    from gazewake_qt.study_compare import OUT_OF_DATE, CompareWindow

    Qt, QTest, pump = base.Qt, base.QTest, base.pump

    class Controller:
        """What the study window asks of the viewer's controller, noted."""

        def __init__(self):
            self.calls: list = []
            self.broken = False

        def pause(self):
            self.calls.append("pause")

        def seek_time(self, ms):
            if self.broken:
                raise RuntimeError("made up")
            self.calls.append(("seek", ms))

    class Viewer(base.FakeViewer):
        def __init__(self, log, name):
            super().__init__(log, name)
            self.ctl = Controller()
            self.rec.start_ns, self.rec.duration_ms, self.rec.route = BEGIN_S * NS, LENGTH_MS, "a route"

    def closed_away(view) -> bool:
        """The window is not there any more: hidden, or deleted already."""
        return not shiboken6.isValid(view) or not view.isVisible()

    class Loading(base.StandInLauncher):
        def finish(self):
            self.window = self.made_window = Viewer(self.log, self.name)       # (the study window lets go of a viewer that it closes)
            self.window.show()
            self.load_window.hide()
            self.ready.emit(self.window)

    class Launchers(base.Factory):
        def __call__(self, thememgr, zip_path, **kw):
            launcher = Loading(self.log, len(self.made) + 1, thememgr, zip_path, **kw)
            self.made.append(launcher)
            return launcher

    def gives(table=None, calls=None):
        """A stand-in for study_jobs.prepare_comparison that gives a made-up table at once."""
        def compare(info, progress=None, cancelled=None):
            if calls is not None:
                calls.append(info)
            progress(0.5, "Reading P01")
            return study_jobs.Comparison(table if table is not None else walk_table(), {}, study_jobs.data_stamp(info))
        return compare

    class Case(base.JobCase):
        def made_up(self, name: str = "moments"):
            """The study of test_study_window in a folder that exists."""
            root = base.fresh(name)
            root.mkdir()
            return base.made_up_study(str(root))

        def study_window(self, info=None, *, link=None, **kw):
            self.told: list = []                                          # what stood in a box on the viewer
            kw.setdefault("notice", lambda viewer, sentence: self.told.append(sentence))
            kw.setdefault("prepare", base.prepared_at_once)
            kw.setdefault("compare", gives())
            kw.setdefault("factory", Launchers())
            found = mock.patch.object(study_jobs, "link_of", return_value=link or study_jobs.Link(linked=True, route=True))
            found.start()
            self.addCleanup(found.stop)
            return self.window(info if info is not None else self.made_up(), **kw)

        def numbers_there(self, w):
            for _ in range(6000):
                pump()
                if not w.comparison.working:
                    return w.comparison
                base._TICK.wait(0.005)
            self.fail("the numbers did not come")

        def compare(self, w):
            """Press "Compare values..." and wait for the window and its numbers."""
            self.assertTrue(w.compare_btn.isEnabled(), w.compare_btn.toolTip())
            w.compare_btn.click()
            self.settle(w)
            self.assertIsNotNone(w.comparison, w.message.text())
            return self.numbers_there(w)

        def ask(self, w, pid: str = "P01", minute_s: int | None = None):
            """What "Show this moment in the video" sends."""
            w.comparison.moment_requested.emit(pid, at(SUMMER, 9, 50) if minute_s is None else minute_s)
            pump()

        def shown(self, w, pid: str = "P01", minute_s: int | None = None):
            """Ask for a moment that needs the participant to be opened, and let the stand-in viewer finish."""
            count = len(self.factory.made)
            self.ask(w, pid, minute_s)
            self.settle(w)
            self.assertEqual(len(self.factory.made), count + 1, (w.message.text(), w.comparison.message.text()))
            self.factory.made[-1].finish()
            pump()
            return self.factory.made[-1].made_window

        def said(self, w) -> str:
            return w.comparison.message.text() if w.comparison.message.isVisible() else ""

    # -------------------------------------------------------------------------------------------------------------------------- the button and its work
    class TheButton(Case):
        def test_it_needs_a_study_with_participants(self):
            w = self.window(folder=None)
            self.assertEqual(w.compare_btn.text(), "Compare values...")
            self.assertFalse(w.compare_btn.isEnabled() or w.compare_values())
            self.assertIn("Open a study folder first.", w.compare_btn.toolTip())
            w = self.window()
            self.assertTrue(w.compare_btn.isEnabled())
            self.assertIn("never changed", w.compare_btn.toolTip())
            empty = base.made_up_study(str(base.fresh("nobody")))
            empty.participants = []
            w = self.window(empty)
            self.assertFalse(w.compare_btn.isEnabled() or w.compare_values())
            self.assertIn("no participants", w.compare_btn.toolTip())
            self.assertIsNone(w.job)

        def test_it_stands_beside_the_study_folder_and_fits_the_smallest_window(self):
            w = self.study_window(size=sw.MIN_SIZE)
            pump()
            self.assertEqual((w.width(), w.height()), sw.MIN_SIZE)
            place, opener = w.compare_btn.mapTo(w, QPoint(0, 0)), w.open_btn.mapTo(w, QPoint(0, 0))
            self.assertEqual(place.y(), opener.y())
            self.assertLessEqual(place.x() + w.compare_btn.width(), w.width())
            self.assertGreaterEqual(w.compare_btn.width(), w.compare_btn.minimumSizeHint().width())
            self.assertLess(w.folder_label.mapTo(w, QPoint(w.folder_label.width(), 0)).x(), place.x() + 1)

        def test_enter_presses_it(self):
            w = self.study_window()
            w.activateWindow()
            w.compare_btn.setFocus()
            QTest.keyClick(w.compare_btn, Qt.Key.Key_Return)
            self.settle(w)
            self.assertIsNotNone(w.comparison)
            self.numbers_there(w)

        def test_while_the_values_are_prepared_nothing_else_can_be_started(self):
            held = base.Held(result=study_jobs.Comparison(walk_table(), {}, "stamp"))
            w = self.study_window(compare=held)
            self.assertTrue(w.compare_values())
            call = self.started(held)
            self.assertEqual(self.usable(w) + [w.compare_btn.isEnabled()], [False] * 4)
            self.assertIn("Wait until the work that runs is finished", w.compare_btn.toolTip())
            self.assertTrue(w.scan_row.isVisible() and w.cancel_btn.isVisible() and w.cancel_shortcut.isEnabled())
            self.assertEqual(w.progress_label.text(), "Preparing the values of all participants... Reading P01: the GPS track")
            self.assertEqual(w.progress.value(), 500)
            self.assertFalse(w.compare_values() or w.open_participant() or w.fix_time() or w.export_table(), "one job at a time")
            self.assertEqual(call.args, (w.info,))
            self.assertIsNone(w.comparison, "nothing is shown before the table is there")
            call.release.set()
            self.settle(w)
            self.assertEqual(self.usable(w) + [w.compare_btn.isEnabled()], [True] * 4)
            self.assertIsInstance(w.comparison, CompareWindow)
            self.numbers_there(w)

        def test_the_other_jobs_disable_it_too(self):
            held = base.Held()
            w = self.study_window(prepare=held)
            w.open_participant()
            call = self.started(held)
            self.assertFalse(w.compare_btn.isEnabled() or w.compare_values())
            call.release.set()
            self.settle(w)
            gate = base.Gate(w.info)
            w._scan = gate
            w.open_folder(w.info.root)
            self.assertTrue(gate.started.wait(30))
            pump()
            self.assertFalse(w.compare_btn.isEnabled() or w.compare_values())
            self.assertIn("Wait until the folder has been read.", w.compare_btn.toolTip())
            gate.release.set()
            self.settle(w)
            self.assertTrue(w.compare_btn.isEnabled())

        def test_the_window_shows_the_table_is_the_only_one_and_keeps_what_was_chosen(self):
            calls: list = []
            w = self.study_window(compare=gives(calls=calls))
            view = self.compare(w)
            self.assertEqual((calls, view.isVisible(), view.is_out_of_date, w.message.text()), ([w.info], True, False, ""))
            self.assertIsNone(view.parent(), "a window of its own, which may lie behind the study window")
            self.assertIs(view.info, w.info)
            self.assertEqual([p.pid for p in view.table.participants], ["P01", "P02", "P03"])
            view.set_pair("emp_steps", "emp_hr_clean")
            view.show_tab(1)
            view.walk_box.setChecked(False)
            view.close()
            self.assertFalse(view.isVisible())
            again = self.compare(w)
            self.assertIs(again, view)
            self.assertTrue(view.isVisible())
            self.assertEqual((view.pair(), view.tabs.currentIndex(), view.walk_box.isChecked()), (("emp_steps", "emp_hr_clean"), 1, False))
            view.showMinimized()
            self.compare(w)
            self.assertFalse(view.windowState() & Qt.WindowState.WindowMinimized)

        def test_cancel_and_escape_stop_it_and_nothing_is_shown(self):
            for how in ("button", "escape"):
                held = base.Held(result=study_jobs.Comparison(walk_table(), {}, "stamp"))
                w = self.study_window(compare=held)
                w.activateWindow()
                w.compare_values()
                call = self.started(held)
                job = w.job
                if how == "button":
                    QTest.mouseClick(w.cancel_btn, Qt.MouseButton.LeftButton)
                else:
                    QTest.keyClick(w.list, Qt.Key.Key_Escape)
                pump()
                self.assertTrue(job.wait(30))
                pump()
                self.assertTrue(call.stopped, how)
                self.assertEqual((w.job, w.comparison, w.message.text()), (None, None, "Comparing the values was cancelled."))
                self.assertTrue(w.compare_btn.isEnabled())

        def test_closing_the_study_window_stops_it(self):
            held = base.Held(result=study_jobs.Comparison(walk_table(), {}, "stamp"))
            w = self.study_window(compare=held)
            w.compare_values()
            call = self.started(held)
            self.assertTrue(w.close())
            pump()
            self.assertTrue(call.ended.is_set() and call.stopped)
            self.assertIsNone(w.comparison)

        def test_a_preparation_that_fails_is_said(self):
            for error, words in ((StudyError("The drive is full."), "The drive is full."), (RuntimeError("x"), "An unexpected error stopped it (RuntimeError)."),
                                 (MemoryError(), study_jobs.NO_MEMORY)):
                def compare(info, progress=None, cancelled=None, error=error):
                    raise error
                w = self.study_window(compare=compare)
                self.assertTrue(w.compare_values())
                self.settle(w)
                self.assertEqual((w.message.text(), w.comparison), (f"[!] The values could not be compared. {words}", None))
                self.assertTrue(w.compare_btn.isEnabled())

        def test_a_window_that_cannot_be_made_or_filled_is_said_and_not_left_half_done(self):
            w = self.study_window(compare=lambda info, progress=None, cancelled=None: study_jobs.Comparison(None, {}, "s"))
            with mock.patch.object(sw.traceback, "print_exc"):
                w.compare_values()
                self.settle(w)
            self.assertEqual(w.message.text(), "[!] The \"Compare values\" window could not be shown (AttributeError).")
            self.assertIsNone(w.comparison)
            w = self.study_window()
            view = self.compare(w)
            with mock.patch.object(view, "set_table", side_effect=KeyError("x")), mock.patch.object(sw.traceback, "print_exc"):
                w.compare_values()
                self.settle(w)
            self.assertEqual((w.comparison, closed_away(view)), (None, True))
            self.assertIn("could not be shown (KeyError)", w.message.text())

    # -------------------------------------------------------------------------------------------------------------------------- old numbers
    class OldNumbers(Case):
        def old(self, w, text: str):
            view = w.comparison
            self.assertTrue(view.is_out_of_date)
            self.assertTrue(view.banner.isVisible())
            self.assertEqual(view.banner.text(), text)
            self.assertIsNone(view.moment())

        def test_a_change_saved_in_the_window_marks_the_numbers_at_once_and_the_button_brings_new_ones(self):
            dialogs: list = []

            def make(info, participant, parent):
                dialogs.append(base.FakeFix(info, participant, parent))
                return dialogs[-1]
            calls: list = []
            w = self.study_window(fix_dialog=make, compare=gives(calls=calls))
            view = self.compare(w)
            view.show_tab(3)
            view.view.activated.emit(view.model.index(0, 0))
            self.assertIsNotNone(view.moment())
            w.fix_time()
            self.assertFalse(view.is_out_of_date, "opening the dialog changes nothing")
            dialogs[0].changed.emit()
            self.old(w, OUT_OF_DATE)
            self.assertIn("a time change was saved or taken back", OUT_OF_DATE)
            self.assertFalse(w.compare_btn.isEnabled() or w.compare_values())
            self.assertFalse(w.show_moment("P01", at(SUMMER, 9, 50)))
            dialogs[0].reject()
            self.settle(w)
            self.assertFalse(w.stale)
            self.old(w, OUT_OF_DATE)                                     # a new reading alone does not bring new numbers
            self.assertEqual(len(calls), 1)
            self.assertIs(self.compare(w), view)
            self.assertFalse(view.is_out_of_date or view.banner.isVisible())
            self.assertEqual(len(calls), 2)

        def test_a_reading_that_fails_after_a_change_leaves_the_numbers_marked_and_the_button_disabled(self):
            dialogs: list = []

            def make(info, participant, parent):
                dialogs.append(base.FakeFix(info, participant, parent))
                return dialogs[-1]
            w = self.study_window(fix_dialog=make)
            view = self.compare(w)
            w.fix_time()
            w._scan = base.raises(StudyError("The folder is gone."))
            dialogs[0].changed.emit()
            dialogs[0].reject()
            self.settle(w)
            self.assertTrue(w.stale and view.is_out_of_date)
            self.assertFalse(w.compare_btn.isEnabled())
            self.assertIn("compared", w.compare_btn.toolTip())

        def test_a_change_saved_elsewhere_that_the_comparing_finds_reads_the_folder_again(self):
            calls: list = []
            scans: list = []

            def compare(info, progress=None, cancelled=None):
                calls.append(info)
                if len(calls) > 1:
                    raise StudyError(study_jobs.CHANGED_ELSEWHERE)
                return study_jobs.Comparison(walk_table(), {}, study_jobs.data_stamp(info))
            info = self.made_up()
            w = self.study_window(info, compare=compare, scan=base.returns(info, scans))
            self.compare(w)
            w.compare_values()
            self.settle(w)
            self.old(w, sw.OUTDATED_OUTSIDE)
            self.assertEqual((len(scans), w.stale), (2, False))
            self.assertEqual(w.message.text(), f"[?] The values were not compared. {study_jobs.CHANGED_ELSEWHERE} The study folder has now been read again: "
                                               "please try once more.")

        def test_a_change_saved_after_the_worker_s_last_look_shows_nothing(self):
            info = self.made_up()
            scans: list = []

            def compare(info_, progress=None, cancelled=None):
                study_corrections.add(info_.root, "gps", SUMMER, "P01", 60, "made up")
                return study_jobs.Comparison(walk_table(), {}, "stamp")
            w = self.study_window(info, compare=compare, scan=base.returns(info, scans))
            w.compare_values()
            self.settle(w)
            self.assertIsNone(w.comparison)
            self.assertEqual(len(scans), 2)
            self.assertIn("The values were not compared.", w.message.text())

        def test_a_change_saved_elsewhere_that_another_button_finds_marks_the_numbers(self):
            w = self.study_window(prepare=lambda *a, **k: study_jobs.Prepared(failure="x", outdated=True))
            self.compare(w)
            self.open_and_wait(w)
            self.settle(w)
            self.old(w, sw.OUTDATED_OUTSIDE)

        def test_a_new_reading_of_the_same_data_leaves_the_numbers_and_one_of_other_data_marks_them(self):
            info = self.made_up()
            export = Path(info.participants[0].zip_path)
            export.parent.mkdir(parents=True)
            export.write_bytes(b"made up")
            w = self.study_window(info)
            view = self.compare(w)
            w.open_folder(info.root)
            self.settle(w)
            self.assertFalse(view.is_out_of_date)
            export.write_bytes(b"made up and longer")
            w.open_folder(info.root)
            self.settle(w)
            self.old(w, sw.OUTDATED_DATA)
            self.assertTrue(view.isVisible())

        def test_files_that_changed_are_noticed_when_a_participant_is_opened(self):
            info = self.made_up()
            w = self.study_window(info)
            view = self.compare(w)
            self.open_and_wait(w)
            self.assertFalse(view.is_out_of_date, "the same data")
            export = Path(info.participants[0].zip_path)
            export.parent.mkdir(parents=True)
            export.write_bytes(b"new")
            self.open_and_wait(w)
            self.old(w, sw.OUTDATED_DATA)

        def test_another_study_closes_it_and_a_folder_that_cannot_be_read_does_not(self):
            first, second = self.made_up("first"), self.made_up("second")
            w = self.study_window(first)
            view = self.compare(w)
            w._scan = base.raises(StudyError("Not a study."))
            w.open_folder(second.root)
            self.settle(w)
            self.assertEqual((w.comparison, view.isVisible(), view.is_out_of_date), (view, True, False))
            w._scan = base.returns(second)
            w.open_folder(second.root)
            self.settle(w)
            self.assertEqual((w.comparison, closed_away(view)), (None, True))
            new = self.compare(w)
            self.assertIsNot(new, view)
            self.assertIs(new.info, second)

        def test_closing_the_study_window_closes_it(self):
            w = self.study_window()
            view = self.compare(w)
            self.assertTrue(w.close())
            self.assertEqual((w.comparison, view.isVisible()), (None, False))
            pump()
            w.show()
            self.settle(w)
            self.assertTrue(self.compare(w).isVisible(), "a window that is shown again can compare again")

        def test_a_window_with_a_dialog_of_its_own_is_closed_but_not_deleted_under_it(self):
            w = self.study_window()
            view = self.compare(w)
            dialog = QDialog(view)
            w.close_comparison()
            pump()
            self.assertFalse(view.isVisible())
            self.assertTrue(view.is_out_of_date, "nothing can be saved from it any more")
            self.assertIs(dialog.parent(), view)

    # -------------------------------------------------------------------------------------------------------------------------- one moment
    class Moments(Case):
        def test_a_row_and_the_button_open_the_participant_and_move_the_video(self):
            w = self.study_window()
            view = self.compare(w)
            self.select(w, 1)
            view.show_tab(3)
            pump()
            row = next(i for i, r in enumerate(view.model.rows) if (r.pid, r.minute_s) == ("P01", at(SUMMER, 9, 50)))
            view.view.activated.emit(view.model.index(row, 0))
            view.moment_btn.click()
            pump()
            self.assertEqual(w.current_participant().pid, "P01", "the list shows who is being opened")
            self.assertEqual(self.said(w), f"Opening {P01}...")
            self.assertEqual(w.message.text(), f"Opening {P01}...")
            self.assertEqual(self.factory.made, [], "the data are prepared first, as for \"Open participant\"")
            self.settle(w)
            launcher, = self.factory.made
            self.assertEqual(launcher.zip_path, w.info.participants[0].zip_path)
            self.assertEqual((launcher.kw["label"], launcher.kw["db_path"]), (P01, base.PREPARED))
            self.assertEqual(self.said(w), f"Opening {P01} in the viewer...")
            launcher.finish()
            # 09:50:00 is 5 minutes 30 seconds after the recording began at 09:44:30
            self.assertEqual(launcher.window.ctl.calls, ["pause", ("seek", 330_000.0)])
            expected = f"{OPEN} The video is at 5:30, where the minute 09:50 begins."
            self.assertEqual((w.message.text(), self.said(w), self.told), (expected, expected, []))
            self.assertEqual(launcher.window.gpx, [], "the route came with the prepared data")

        def test_the_open_viewer_of_the_participant_is_used_again(self):
            w = self.study_window()
            self.compare(w)
            viewer = self.shown(w)
            viewer.showMinimized()
            self.select(w, 1)
            self.ask(w, "P01", at(SUMMER, 9, 55))
            self.assertIsNone(w.job, "nothing is prepared")
            self.assertEqual(len(self.factory.made), 1)
            self.assertEqual(viewer.ctl.calls[-2:], ["pause", ("seek", 630_000.0)])
            self.assertFalse(viewer.windowState() & Qt.WindowState.WindowMinimized)
            self.assertEqual(self.said(w), f"{OPEN} The video is at 10:30, where the minute 09:55 begins.")
            self.assertEqual(w.current_participant().pid, "P01")

        def test_a_viewer_opened_with_the_button_is_used_too(self):
            w = self.study_window()
            self.compare(w)
            self.open_and_wait(w)
            self.factory.made[0].finish()
            viewer = self.factory.made[0].window
            self.assertEqual(viewer.ctl.calls, [], "\"Open participant\" moves nothing")
            self.ask(w)
            self.assertEqual((len(self.factory.made), viewer.ctl.calls), (1, ["pause", ("seek", 330_000.0)]))

        def test_new_numbers_of_the_same_data_keep_the_viewer(self):
            w = self.study_window()
            self.compare(w)
            viewer = self.shown(w)
            self.compare(w)
            w.open_folder(w.info.root)
            self.settle(w)
            self.assertFalse(w.comparison.is_out_of_date)
            self.ask(w)
            self.assertEqual((len(self.factory.made), viewer.ctl.calls.count("pause")), (1, 2))

        def test_it_is_opened_again_when_the_data_changed_since_it_was_opened(self):
            info = self.made_up()
            w = self.study_window(info)
            self.compare(w)
            first = self.shown(w)
            export = Path(info.participants[0].zip_path)
            export.parent.mkdir(parents=True)
            export.write_bytes(b"new")
            self.compare(w)                                              # the numbers are now those of the new data, the viewer still holds the old
            second = self.shown(w)
            self.assertIsNot(second, first)
            self.assertFalse(first.isVisible())
            self.assertEqual(first.ctl.calls, ["pause", ("seek", 330_000.0)], "the old viewer was not moved again")
            self.assertEqual(second.ctl.calls, ["pause", ("seek", 330_000.0)])

        def test_files_that_changed_after_the_numbers_and_the_viewer_open_it_again_and_mark_the_numbers(self):
            info = self.made_up()
            w = self.study_window(info)
            view = self.compare(w)
            first = self.shown(w)
            export = Path(info.participants[0].zip_path)
            export.parent.mkdir(parents=True)
            export.write_bytes(b"new")                                   # neither the numbers nor the viewer know of it
            second = self.shown(w)
            self.assertIsNot(second, first)
            self.assertFalse(first.isVisible())
            self.assertEqual(first.ctl.calls, ["pause", ("seek", 330_000.0)], "the old viewer was not moved again")
            self.assertEqual(second.ctl.calls, ["pause", ("seek", 330_000.0)])
            self.assertEqual((view.is_out_of_date, view.banner.text()), (True, sw.OUTDATED_DATA))

        def test_it_is_opened_again_for_another_participant_and_after_the_person_closed_it(self):
            w = self.study_window()
            self.compare(w)
            first = self.shown(w)
            second = self.shown(w, "P02", at(SUMMER, 14, 2))
            self.assertFalse(first.isVisible())
            self.assertEqual((w.current_participant().pid, self.factory.made[1].kw["label"]), ("P02", "P02 - 3 Jun 2031"))
            second.close()
            third = self.shown(w, "P02", at(SUMMER, 14, 2))
            self.assertIsNot(third, second)

        def test_a_viewer_that_shows_another_participant_is_not_used(self):
            w = self.study_window()
            self.compare(w)
            self.shown(w, "P02", at(SUMMER, 14, 2))
            self.select(w, 0)
            self.shown(w, "P01")
            self.assertEqual(len(self.factory.made), 2)

        def test_a_number_used_twice_opens_the_folder_that_the_table_holds(self):
            info = self.made_up()
            other = base.participant_one(os.path.join(info.root, "other P01"))
            other.day = WINTER
            info.participants.insert(0, other)
            table = walk_table((("P01", SUMMER, (9, 45), 2),))
            w = self.study_window(info, compare=gives(table))
            self.compare(w)
            self.shown(w)
            self.assertEqual(self.factory.made[0].zip_path, info.participants[1].zip_path)
            self.assertIs(w.current_participant(), info.participants[1])
            self.select(w, 0)                                             # the other P01 opened by hand is not taken for it
            self.open_and_wait(w)
            self.factory.made[1].finish()
            self.shown(w)
            self.assertEqual(self.factory.made[2].zip_path, info.participants[1].zip_path)

        def test_a_minute_beside_the_recording_is_said_also_on_the_viewer(self):
            w = self.study_window()
            self.compare(w)
            viewer = self.shown(w, "P01", at(SUMMER, 9, 40))
            self.assertEqual(viewer.ctl.calls[-1], ("seek", 0.0))
            before = (f"[?] {OPEN} The minute 09:40 is not in the video: the recording began only at 09:44:30. The video shows its first picture.")
            self.assertEqual((self.said(w), w.message.text(), self.told), (before, before, [before]))
            self.ask(w, "P01", at(SUMMER, 10, 1))
            self.assertEqual(viewer.ctl.calls[-1], ("seek", LENGTH_MS))
            after = f"[?] {OPEN} The minute 10:01 is not in the video: the recording had ended at 10:01:00. The video shows its last picture."
            self.assertEqual((self.said(w), self.told), (after, [before, after]))
            self.ask(w, "P01", at(SUMMER, 9, 44))
            self.assertEqual(viewer.ctl.calls[-1], ("seek", 0.0))
            self.assertEqual(self.said(w), f"{OPEN} The recording began at 09:44:30, during the minute 09:44, so the video shows its first picture.")
            self.assertEqual(len(self.told), 2, "a minute that the recording begins in needs no box")

        def test_values_that_the_viewer_could_not_take_do_not_stop_the_jump(self):
            for link in (study_jobs.Link(why="the test says so"), study_jobs.Link(linked=True)):
                w = self.study_window(link=link)
                self.compare(w)
                viewer = self.shown(w)
                self.assertEqual(viewer.ctl.calls, ["pause", ("seek", 330_000.0)])
                self.assertEqual(viewer.gpx, [w.info.participants[0].gpx_path])
                self.assertIn("the minute 09:50 begins.", self.said(w))
                self.assertEqual(self.said(w), w.message.text())
                if not link.linked:
                    self.assertTrue(self.said(w).startswith("[?] "))
                    self.assertIn("because the test says so.", self.said(w))
                    self.assertEqual(self.told, [self.said(w)])

        def test_without_the_prepared_data_the_jump_is_made_and_the_next_one_opens_again(self):
            w = self.study_window(prepare=lambda *a, **k: study_jobs.Prepared(failure="The study database could not be saved."))
            self.compare(w)
            with mock.patch.object(sw.data, "find_database", return_value=None):
                viewer = self.shown(w)
                self.assertEqual(viewer.ctl.calls, ["pause", ("seek", 330_000.0)])
                for part in ("[!]", "could not be prepared", "the minute 09:50 begins."):
                    self.assertIn(part, self.said(w))
                self.shown(w)
            self.assertEqual(len(self.factory.made), 2)

        def test_a_video_that_cannot_be_moved_is_said(self):
            w = self.study_window()
            self.compare(w)
            viewer = self.shown(w)
            viewer.ctl.broken = True
            with mock.patch.object(sw.traceback, "print_exc"):
                self.ask(w)
            self.assertEqual(self.said(w), f"[!] {OPEN} The video could not be moved to the minute 09:50 (RuntimeError).")
            self.assertEqual(self.told, [self.said(w)])

        # ---- refused: nothing is shown and the reason is said
        def refused(self, w, words: str, pid: str = "P01", minute_s: int | None = None, made: int = 0):
            self.ask(w, pid, minute_s)
            self.settle(w)
            self.assertIn(words, self.said(w))
            self.assertEqual(len(self.factory.made), made)

        def test_while_something_runs_it_is_not_opened(self):
            held = base.Held(result=study_jobs.Comparison(walk_table(), {}, "stamp"))
            w = self.study_window()
            self.compare(w)
            w._compare = held
            w.compare_values()
            call = self.started(held)
            self.ask(w)
            self.assertEqual(self.said(w), "The moment was not shown. Wait until the work that runs is finished, or cancel it.")
            self.assertEqual((len(held.calls), self.factory.made), (1, []))
            self.assertIn("Preparing the values", w.progress_label.text())
            call.release.set()
            self.settle(w)
            self.numbers_there(w)
            gate = base.Gate(w.info)
            w._scan = gate
            w.open_folder(w.info.root)
            self.assertTrue(gate.started.wait(30))
            pump()
            self.ask(w)
            self.assertEqual(self.said(w), "The moment was not shown. Wait until the folder has been read.")
            gate.release.set()
            self.settle(w)

        def test_a_change_saved_elsewhere_is_noticed_first_and_nothing_is_closed(self):
            info = self.made_up()
            scans: list = []
            w = self.study_window(info, scan=base.returns(info, scans))
            view = self.compare(w)
            viewer = self.shown(w)
            study_corrections.add(info.root, "gps", SUMMER, "P01", 60, "made up")
            self.ask(w, "P01", at(SUMMER, 9, 55))
            self.assertEqual(self.said(w), f"[?] The moment was not shown. {study_jobs.CHANGED_ELSEWHERE}")
            self.assertTrue(view.is_out_of_date)
            self.assertEqual(view.banner.text(), sw.OUTDATED_OUTSIDE)
            self.settle(w)
            self.assertEqual((len(scans), len(self.factory.made), viewer.isVisible()), (2, 1, True))
            self.assertEqual(viewer.ctl.calls, ["pause", ("seek", 330_000.0)])
            self.assertIn("The moment was not shown.", w.message.text())

        def test_a_change_found_while_the_data_are_prepared_is_said_there_too(self):
            w = self.study_window(prepare=lambda *a, **k: study_jobs.Prepared(failure="x", outdated=True))
            self.compare(w)
            self.refused(w, f"[?] {P01} was not opened. {study_jobs.CHANGED_ELSEWHERE}")

        def test_a_participant_that_cannot_be_opened_is_said(self):
            w = self.study_window()
            self.compare(w)
            self.refused(w, "[!] P03 - 14 Jan 2031 cannot be opened: there is no single eye-tracker export", "P03", at(WINTER, 11, 2, offset=1))
            self.refused(w, "The moment was not shown. P09 is not among the participants", "P09")
            with mock.patch.object(sw.data, "resolve_time_zone", side_effect=sw.data.TimeZoneProblem("The zone is not known.")):
                self.refused(w, f"[!] {P01} cannot be opened. The zone is not known.")

        def test_a_viewer_that_refuses_to_close_is_said(self):
            w = self.study_window()
            self.compare(w)
            viewer = self.shown(w, "P02", at(SUMMER, 14, 2))
            viewer.refuse = True
            self.refused(w, f"did not close, so {P01} was not opened.", made=1)
            self.assertIsNone(w.job)
            self.assertTrue(viewer.isVisible())

        def test_a_second_request_while_the_earlier_viewer_asks_whether_to_close_is_refused(self):
            w = self.study_window()
            self.compare(w)
            viewer = self.shown(w, "P02", at(SUMMER, 14, 2))
            heard: list = []
            real_close = viewer.closeEvent

            def asks(ev):
                heard.append((w.show_moment("P01", at(SUMMER, 9, 55)), self.said(w)))
                real_close(ev)
            viewer.closeEvent = asks
            self.shown(w)
            self.assertEqual(heard, [(False, "The moment was not shown. A participant is being opened at this moment.")])
            self.assertEqual(len(self.factory.made), 2)

        def test_a_participant_with_changes_is_not_opened_when_nothing_can_be_prepared(self):
            info = self.made_up()
            study_corrections.add(info.root, "gps", SUMMER, "P01", 60, "made up")
            info.corrections = study_corrections.active(study_corrections.load(info.root))
            w = self.study_window(info, prepare=lambda *a, **k: study_jobs.Prepared(failure="The drive is full."))
            self.compare(w)
            self.refused(w, study_jobs.refused_sentence(P01, "The drive is full."))

            def broken(*_a, **_k):
                raise StudyError("The files are gone.")
            w._prepare = broken
            self.refused(w, study_jobs.refused_sentence(P01, "The files are gone."))

        def test_cancel_is_said_in_both_windows(self):
            held = base.Held()
            w = self.study_window(prepare=held)
            self.compare(w)
            self.ask(w)
            self.started(held)
            w.cancel_btn.click()
            pump()
            self.assertEqual((self.said(w), w.message.text()), (f"Opening {P01} was cancelled.", f"Opening {P01} was cancelled."))
            self.assertTrue(w.end_jobs())
            self.assertEqual(self.factory.made, [])

        def test_the_end_of_another_job_is_not_said_there(self):
            held = base.Held()
            w = self.study_window(prepare=held)
            self.compare(w)
            w.open_participant()
            self.started(held)
            w.cancel_job()
            self.assertEqual(self.said(w), "")

        def test_a_viewer_that_fails_is_closed_while_loading_or_cannot_be_made_is_said(self):
            w = self.study_window()
            self.compare(w)
            self.ask(w)
            self.settle(w)
            self.factory.made[0].failed.emit("The zip is damaged.")
            self.assertEqual(self.said(w), f"[!] {P01} could not be opened. The zip is damaged.")
            self.ask(w)
            self.settle(w)
            self.factory.made[1].load_window.close()
            self.assertEqual(self.said(w), f"Opening {P01} was cancelled.")
            self.assertEqual(self.factory.made[1].window, None)

            def broken(*args, **kwargs):
                raise RuntimeError("No video player can be made.")
            w._launcher_factory = broken
            w.close_viewer()
            self.ask(w)
            self.settle(w)
            self.assertEqual(self.said(w), f"[!] {P01} could not be opened. No video player can be made.")

        def test_a_viewer_that_is_closed_again_because_of_foreign_data_is_not_moved(self):
            w = self.study_window(link=study_jobs.Link(withhold=True, why="made up"))
            self.compare(w)
            viewer = self.shown(w)
            self.assertIsNone(w.launcher)
            self.assertFalse(viewer.isVisible())
            self.assertEqual(viewer.ctl.calls, [])
            self.assertTrue(self.said(w).startswith(f"[!] {P01} was closed again"), self.said(w))
            self.assertIn("made up", self.said(w))

        def test_a_viewer_that_still_loads_when_a_change_is_saved_is_stopped_and_that_is_said(self):
            dialogs: list = []

            def make(info, participant, parent):
                dialogs.append(base.FakeFix(info, participant, parent))
                return dialogs[-1]
            w = self.study_window(fix_dialog=make)
            self.compare(w)
            self.ask(w)
            self.settle(w)
            w.fix_time()
            dialogs[0].changed.emit()
            self.assertEqual(self.said(w), sw.STOPPED_OPENING)
            self.factory.made[0].finish()
            self.assertEqual(self.factory.made[0].window.ctl.calls, [])
            dialogs[0].reject()
            self.settle(w)

        def test_another_moment_while_the_viewer_loads_replaces_the_first(self):
            w = self.study_window()
            self.compare(w)
            self.ask(w)
            self.settle(w)
            viewer = self.shown(w, "P01", at(SUMMER, 9, 55))
            first = self.factory.made[0]
            first.finish()                                                # it had read everything before it was given up
            self.assertFalse(first.window.isVisible())
            self.assertEqual(first.window.ctl.calls, [])
            self.assertEqual(viewer.ctl.calls, ["pause", ("seek", 630_000.0)])
            self.assertIn("the minute 09:55 begins.", self.said(w))

        def test_the_clock_times_are_those_of_the_study_asked_from_also_when_another_one_has_been_read_meanwhile(self):
            first, other = self.made_up("vienna"), self.made_up("abroad")
            other.settings = type(other.settings)(local_tz="UTC")
            w = self.study_window(first)
            self.compare(w)
            self.ask(w)
            self.settle(w)
            w._scan = base.returns(other)
            w.open_folder(other.root)
            self.settle(w)
            self.assertIs(w.info, other)
            self.factory.made[0].finish()                                # the viewer of the first study is there only now
            pump()
            self.assertEqual(self.factory.made[0].window.ctl.calls, ["pause", ("seek", 330_000.0)])
            self.assertIn("The video is at 5:30, where the minute 09:50 begins.", w.message.text())

        def test_numbers_that_are_old_send_nowhere(self):
            w = self.study_window()
            view = self.compare(w)
            view.mark_out_of_date()
            self.assertFalse(w.show_moment("P01", at(SUMMER, 9, 50)))
            self.assertEqual((self.factory.made, w.job), ([], None))
            w.close_comparison()
            self.assertFalse(w.show_moment("P01", at(SUMMER, 9, 50)))

    # -------------------------------------------------------------------------------------------------------------------------- the real study and viewer
    @unittest.skipUnless(base.HAVE_AV, "PyAV is needed to make the clip that the viewer plays")
    class TheRealViewer(base.RealStudy):
        """P01 walks from 10:00 to 10:04, recorded by the eye tracker from 10:00:30 to 10:03:30; P02 from 13:30, recorded from 13:30:30. The made-up video has
        40 pictures, one every 4.5 seconds."""

        def built_study(self):
            built = self.good_clocks()
            self.real_export(built.person("P01"), 1)
            # the recording information of P02 names a start 1.5 s after the first picture: the viewer then counts from the first picture
            late = built.person("P02")
            self.real_export(late, 2, start_time=late.eye[0] * NS + 1_500_000_000)
            return built

        def comparing(self, w):
            w.compare_btn.click()
            self.wait_for(lambda: w.job is None and w.comparison is not None and not w.comparison.working, "the values")
            return w.comparison

        def press_row(self, view, pid: str, minute_s: int):
            """Click the minute in the "Table" tab, then "Show this moment in the video"."""
            view.show_tab(3)
            base.pump()
            row = next(i for i, r in enumerate(view.model.rows) if (r.pid, r.minute_s) == (pid, minute_s))
            index = view.model.index(row, 0)
            view.view.scrollTo(index)
            base.QTest.mouseClick(view.view.viewport(), base.Qt.MouseButton.LeftButton, base.Qt.KeyboardModifier.NoModifier,
                                  view.view.visualRect(index).center())
            self.assertEqual(view.moment(), (pid, minute_s))
            view.moment_btn.click()

        def lands(self, w, ms: float, picture: int):
            self.wait_for(lambda: w.job is None and w.launcher is not None and w.launcher.window is not None
                          and w.launcher.window.ctl.frame_index == picture and "minute" in w.message.text(), f"the picture {picture}")
            shown = w.launcher.window
            for _ in range(20):                                           # nothing moves it on afterwards
                base.pump()
            self.assertAlmostEqual(shown.ctl.playhead_ms, ms, delta=0.5)
            self.assertEqual((shown.ctl.frame_index, shown.ctl.playing), (picture, False))
            self.assertEqual(w.comparison.message.text(), w.message.text())
            return shown

        def test_from_a_minute_of_the_table_to_the_picture_of_the_video(self):
            built = self.built_study()
            one, two = built.person("P01"), built.person("P02")
            walk_one = ss.local_s(D1, "10:00")
            self.assertEqual((one.start_s, one.eye), (walk_one, (walk_one + 30, walk_one + 210)))
            files = base.outside_own_folder(ss.snapshot(self.root))
            told: list = []
            w = self.study(notice=lambda window, text: told.append(text))
            view = self.comparing(w)
            self.assertEqual([p.pid for p in view.table.participants], ["P01", "P02"])
            self.assertFalse(view.is_out_of_date)

            self.press_row(view, "P01", walk_one + 120)                    # 10:02:00 is 90 s after 10:00:30: picture 20 of one every 4.5 s
            shown = self.lands(w, 90_000.0, 20)
            self.assertEqual((shown.rec.label, shown.rec.start_ns), ("P01 - 4 Mar 2031", one.eye[0] * NS))
            self.assertEqual(shown.rec.frame_index_at(90_000.0), 20)
            self.assertIn("The video is at 1:30, where the minute 10:02 begins.", w.message.text())
            self.assertTrue(shown.isVisible())
            self.assertIn("emp_hr_bpm", [t.id for t in shown.rec.tracks], "opened with the prepared data, as \"Open participant\" does")

            shown.ctl.play()
            self.press_row(view, "P01", walk_one + 60)                     # 10:01:00 is 30 s after the start: picture 6 (27.0 s to 31.5 s)
            self.assertIs(self.lands(w, 30_000.0, 6), shown, "the viewer that is open is used")

            self.press_row(view, "P01", walk_one)                          # the recording begins during the first minute of the walk
            self.assertIs(self.lands(w, 0.0, 0), shown)
            self.assertIn("The recording began at 10:00:30, during the minute 10:00", w.message.text())
            self.assertEqual(told, [])

            view.moment_requested.emit("P01", walk_one + 480)              # 10:08: after the recording
            self.assertIs(self.lands(w, shown.ctl.duration_ms, 39), shown)
            self.assertIn("the recording had ended at 10:03:30", w.message.text())
            self.assertEqual(told, [w.message.text()])
            self.assertTrue(w.message.text().startswith("[?] "))

            walk_two = ss.local_s(D1, "13:30")
            self.press_row(view, "P02", walk_two + 120)                    # again 90 s after the first picture, not 88.5 s after the start of info.json
            other = self.lands(w, 90_000.0, 20)
            self.assertIsNot(other, shown)
            self.assertEqual((other.rec.label, other.rec.start_ns), ("P02 - 4 Mar 2031", two.eye[0] * NS))
            self.assertFalse(view.is_out_of_date)
            self.assertEqual(base.outside_own_folder(ss.snapshot(self.root)), files, "the data files of the study are as they were")

        def test_a_saved_correction_marks_the_numbers_and_the_new_ones_open_the_viewer_again(self):
            self.built_study()
            walk_one = ss.local_s(D1, "10:00")
            w = self.study(notice=lambda window, text: None)
            view = self.comparing(w)
            view.moment_requested.emit("P01", walk_one + 120)
            first = self.lands(w, 90_000.0, 20)
            study_corrections.add(self.root, "wrist", D1, "P01", 60, "made up")
            view.moment_requested.emit("P01", walk_one + 60)               # saved elsewhere: nothing is shown, the folder is read again
            self.assertTrue(view.is_out_of_date)
            self.assertIn("The moment was not shown.", view.message.text())
            self.wait_for(lambda: w.scanner is None and not w.stale, "the new reading")
            self.assertEqual(first.ctl.playhead_ms, 90_000.0)
            self.assertIs(self.comparing(w), view)
            self.assertFalse(view.is_out_of_date)
            self.assertEqual([c.source for c in view.table.corrections], ["wrist"])
            view.moment_requested.emit("P01", walk_one + 60)
            self.wait_for(lambda: w.job is None and w.launcher is not None and w.launcher.window is not None, "the viewer")
            self.assertIsNot(w.launcher.window, first)
            second = self.lands(w, 30_000.0, 6)
            self.assertFalse(first.isVisible())
            self.assertTrue(second.isVisible())
            self.assertIn("with your saved time changes", w.message.text())


if __name__ == "__main__":
    unittest.main()
