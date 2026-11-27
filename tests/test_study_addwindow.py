""""Add data..." in the study window (gazewake_qt/study_window.py with study_adddialog.py and study_add.py): the button and files dropped on the window, what is
locked and marked as out of date while and after files are added, a chosen folder that holds nothing yet, and reading the folder again.

Most tests use the hand-made study of tests/test_study_window.py with a stand-in for the dialog (the test says what it copied). The tests further down use a
made-up study on disk (tests/study_synthetic.py) with the real dialog, the real copying and the real reading; the last ones go the whole way: downloads of a new
participant are dropped on the window and added, the folder is read again, and that participant is opened in the real viewer, compared and exported.

Everything is made up (days in 2031). Qt runs offscreen only, no file dialog is opened (the two choosers of the dialog are replaced, and Qt's own are made to
fail if anything asks them), and nothing outside the temporary folders of the tests is written.

Run (default Python: the tests without Qt):               python -I -B -X utf8 tests/test_study_addwindow.py
Run (the virtual environment of the desktop app, all):    <venv>/Scripts/python.exe -I -B -X utf8 tests/test_study_addwindow.py
"""
import copy
import csv
import os
import shutil
import sys
import threading
import unittest
import warnings
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_study_window as base  # noqa: E402  (sets up the paths and the offscreen platform)
import contract  # noqa: E402
import test_study_add as downloads  # noqa: E402
import test_study_adddialog as of_dialog  # noqa: E402
import test_study_moment as moment  # noqa: E402
from gazewake_qt import study_add as sa  # noqa: E402
from gazewake_qt import study_corrections, study_scan  # noqa: E402
from gazewake_qt.study_model import SOURCES, StudyError  # noqa: E402

setUpModule, tearDownModule = base.setUpModule, base.tearDownModule
ss = base.ss
D1, SUMMER, WINTER = base.D1, base.SUMMER, base.WINTER


def new_folder(name: str) -> Path:
    """An empty folder, some levels down (the search for an older program's database looks a few folders upwards)."""
    root = base.fresh(name) / "x" / "y" / "z" / "study"
    root.mkdir(parents=True)
    return root


def report(*people, files: int = 3, cancelled: bool = False, left: bool = False) -> sa.Report:
    """What the dialog tells after a copy: `files` new files for each of `people` ((number, day)); without people, `files` files that belong to nobody."""
    added = [sa.Added(n, f"made-up {n}", "gps", day, pid, [f"file {n}-{i}" for i in range(files)]) for n, (pid, day) in enumerate(people)]
    if not people and files:
        added = [sa.Added(0, "air.csv", "air", SUMMER, None, [f"file {i}" for i in range(files)])]
    return sa.Report(added, [], cancelled, 0, left)


# ------------------------------------------------------------------------------------------------------------------------------ without Qt
class SourceRules(unittest.TestCase):
    def test_the_files_are_ascii_with_lf_line_ends_and_small(self):
        for rel in ("gazewake_qt/study_window.py", "gazewake_qt/study_add.py", "gazewake_qt/study_adddialog.py", "gazewake_qt/study_scan.py",
                    "tests/test_study_addwindow.py", "tests/test_study_window.py"):
            raw = (base.ROOT / rel).read_bytes()
            self.assertNotIn(b"\r", raw, rel)
            raw.decode("ascii")
            self.assertLess(len(raw), 200_000, rel)
        own = (base.ROOT / "tests" / "test_study_addwindow.py").read_bytes()
        self.assertLessEqual(max(len(line) for line in own.split(b"\n")), 160)


class WhereAStudyCanStart(unittest.TestCase):
    """study_add.can_start_study, study_scan.NoStudyData and what a report says about files that stayed."""

    def test_a_folder_that_holds_nothing_yet(self):
        root = new_folder("start")
        self.assertTrue(sa.can_start_study(root))
        (root / "empty" / "deeper").mkdir(parents=True)
        (root / "desktop.ini").write_bytes(b"made up")
        self.assertTrue(sa.can_start_study(str(root)), "empty folders and what the system makes do not count")
        (root / "_gazewake" / "weather").mkdir(parents=True)
        (root / "_gazewake" / "weather" / "station.csv").write_bytes(downloads.weather_bytes())
        self.assertTrue(sa.can_start_study(root), "GazeWake's own folder does not count")
        with self.assertRaises(study_scan.NoStudyData):
            study_scan.scan_study(str(root))

    def test_a_folder_with_files_or_days_or_none_at_all(self):
        for name, make in (("a file", lambda r: (r / "notes.txt").write_bytes(b"x")), ("a day folder", lambda r: (r / "310304").mkdir()),
                           ("a deep file", lambda r: ((r / "a" / "b").mkdir(parents=True), (r / "a" / "b" / "x.csv").write_bytes(b"x")))):
            root = new_folder("not empty")
            make(root)
            before = ss.snapshot(root)
            self.assertFalse(sa.can_start_study(root), name)
            self.assertEqual(ss.snapshot(root), before, name)
        for gone in (str(base.fresh("never made")), "", "\\\\no-such-server.invalid\\share\\study"):
            self.assertFalse(sa.can_start_study(gone), gone)

    def test_a_folder_whose_saved_changes_are_damaged_is_not_offered(self):
        root = new_folder("damaged")
        (root / "_gazewake").mkdir()
        (root / "_gazewake" / "corrections.json").write_bytes(b"{ not written to the end")
        self.assertFalse(sa.can_start_study(root))
        with self.assertRaises(StudyError) as caught:
            study_scan.scan_study(str(root))
        self.assertNotIsInstance(caught.exception, study_scan.NoStudyData)

    def test_only_the_missing_data_are_the_refusal_that_a_new_study_follows(self):
        self.assertTrue(issubclass(study_scan.NoStudyData, StudyError))
        root = new_folder("two")
        for parent in ("one", "two"):
            (root / parent / "310304" / "P01").mkdir(parents=True)
        with self.assertRaises(StudyError) as caught:
            study_scan.scan_study(str(root))
        self.assertNotIsInstance(caught.exception, study_scan.NoStudyData, "two data folders")

    def test_a_report_says_when_files_stayed(self):
        self.assertFalse(sa.Report().left_behind)
        self.assertNotIn("still in the study", report(("P01", D1)).summary)
        self.assertEqual(report(files=0, left=True).summary,
                         "Nothing was added to the study. Some files that had been copied could not be removed again and are still in the study.")


if base.HAVE_QT:
    from PySide6.QtCore import QMimeData, QPoint, QPointF, QSettings, QUrl, Signal
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QWidget

    from gazewake_qt import study_adddialog as ad
    from gazewake_qt import study_window as sw

    Qt, QTest, pump = base.Qt, base.QTest, base.pump

    class FakeAdd(QDialog):
        """Stands for study_adddialog.AddDataDialog: the test says what was copied."""
        adding = Signal()
        added = Signal(object)

        def __init__(self, folder, info, parent, paths):
            super().__init__(parent)
            self.given = (folder, info, parent, list(paths))
            self.paths = list(paths)
            self.changed_files = False
            self.setWindowModality(Qt.WindowModality.WindowModal)

        def add_paths(self, paths) -> bool:
            self.paths += paths
            return True

        def copies(self, found) -> None:
            """As the real dialog: it says that it begins to copy, and tells what was added; None: it broke off; nothing when nothing was added."""
            self.adding.emit()
            if found is None or found.files_added or found.left_behind:
                self.changed_files = True
                self.added.emit(found)

    def refuse_chooser(*_args):
        raise AssertionError("no file dialog was expected")

    def no_file_dialogs(case) -> None:
        for name in ("getOpenFileName", "getOpenFileNames", "getExistingDirectory", "getSaveFileName"):
            patch = mock.patch.object(QFileDialog, name, side_effect=AssertionError("a test opened a file dialog"))
            patch.start()
            case.addCleanup(patch.stop)

    def shut_add_dialogs(case) -> None:
        for w in case.keep:
            if isinstance(w, sw.StudyWindow) and w.add_dialog is not None:
                w.add_dialog.reject()

    def workers() -> list:
        return [t for t in threading.enumerate() if t.name == "gazewake-add" and t.is_alive()]

    def mime_of(*what) -> QMimeData:
        data = QMimeData()
        data.setUrls([u if isinstance(u, QUrl) else QUrl.fromLocalFile(str(u)) for u in what])
        return data

    def drag_events(data, actions=None, at=QPoint(40, 200)) -> list:
        actions = Qt.DropAction.CopyAction | Qt.DropAction.MoveAction if actions is None else actions
        with warnings.catch_warnings():                           # PySide marks these constructors as old; there are no newer ones for a test
            warnings.simplefilter("ignore", DeprecationWarning)
            events = [QDragEnterEvent(at, actions, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
                      QDragMoveEvent(at, actions, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier),
                      QDropEvent(QPointF(at), actions, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)]
        for ev in events:
            ev.setDropAction(Qt.DropAction.MoveAction)            # as when the person holds Shift: the files' program would delete them
            ev.ignore()
        return events

    def drop(window, *what, actions=None) -> list:
        """Drag files and addresses onto a window and drop them; the three events, to be asked what was done with them."""
        data = mime_of(*what)
        events = drag_events(data, actions)
        for ev in events:
            QApplication.sendEvent(window, ev)
        pump()
        return events

    class Case(moment.Case):
        """The hand-made study of test_study_window with a stand-in "Add data" dialog (and the stand-ins of test_study_moment)."""

        def setUp(self):
            super().setUp()
            no_file_dialogs(self)
            self.dialogs: list = []

        def tidy(self):
            shut_add_dialogs(self)
            super().tidy()

        def add_window(self, info=None, **kw):
            def make(folder, info_, parent, paths):
                self.dialogs.append(FakeAdd(folder, info_, parent, paths))
                return self.dialogs[-1]
            kw.setdefault("add_dialog", make)
            return self.study_window(info, **kw)

        def everything(self, w) -> list:
            return [b.isEnabled() for b in (w.participant_btn, w.fix_btn, w.export_btn, w.compare_btn, w.add_btn)]

        def press(self, w) -> "FakeAdd":
            self.assertTrue(w.add_btn.isEnabled(), w.add_btn.toolTip())
            count = len(self.dialogs)
            w.add_btn.click()
            pump()
            self.assertEqual(len(self.dialogs), count + 1, w.message.text())
            return self.dialogs[-1]

        def closed(self, w, dialog) -> None:
            """Close the dialog and wait for the reading that may follow."""
            dialog.reject()
            pump()
            self.settle(w)

    # -------------------------------------------------------------------------------------------------------------------------- the button
    class TheButton(Case):
        def test_it_stands_in_the_top_row_and_needs_a_chosen_folder(self):
            w = self.window(folder=None)
            self.assertEqual(w.add_btn.text(), "Add data...")
            self.assertFalse(w.add_btn.isEnabled() or w.add_data())
            self.assertIn("Open a study folder first (for a new study, an empty folder).", w.add_btn.toolTip())
            self.assertIn("For a new study, pick an empty folder.", w.empty.text())
            for size in (sw.MIN_SIZE, (895, 432), (1280, 688)):
                w = self.add_window(size=size)
                pump()
                self.assertEqual((w.width(), w.height()), size)
                self.assertTrue(w.add_btn.isEnabled())
                self.assertIn("Your downloads are not changed", w.add_btn.toolTip())
                rows = [(part, part.mapTo(w, QPoint(0, 0))) for part in (w.open_btn, w.folder_label, w.add_btn, w.compare_btn)]
                self.assertEqual(len({place.y() for part, place in rows if part is not w.folder_label}), 1, size)
                for (left, a), (right, b) in zip(rows, rows[1:]):
                    self.assertLessEqual(a.x() + left.width(), b.x(), (size, left, right))
                self.assertLessEqual(rows[-1][1].x() + w.compare_btn.width(), w.width(), size)
                for part in (w.open_btn, w.add_btn, w.compare_btn):
                    self.assertGreaterEqual(part.width(), part.minimumSizeHint().width(), (size, part.text()))
                self.assertGreater(w.folder_label.width(), 150, "the folder can still be read")

        def test_a_study_without_participants_can_receive_files(self):
            info = base.made_up_study(str(base.fresh("nobody yet")))
            info.participants = []
            Path(info.root).mkdir()
            w = self.add_window(info)
            self.assertEqual(self.everything(w), [False, False, False, False, True])
            self.assertEqual(self.press(w).given[:2], (info.root, info))

        def test_the_dialog_gets_the_folder_and_the_study_and_while_it_is_open_everything_else_waits(self):
            asked: list = []
            calls: list = []
            info = self.made_up()
            w = self.add_window(info, scan=base.returns(info, calls), choose_folder=lambda *a: asked.append(a) or "")
            view = self.compare(w)
            d = self.press(w)
            self.assertEqual(d.given, (info.root, info, w, []))
            self.assertIs(w.add_dialog, d)
            self.assertTrue(d.isVisible())
            self.assertEqual(self.everything(w), [False] * 5)
            for button in (w.add_btn, w.fix_btn, w.export_btn, w.compare_btn, w.participant_btn):
                self.assertIn("Close the &quot;Add data&quot; window first.", button.toolTip(), button.text())
            self.assertFalse(w.open_participant() or w.fix_time() or w.export_table() or w.compare_values() or w.add_data())
            w.list.openRequested.emit()
            self.assertEqual((len(self.dialogs), w.job, self.factory.made, w.fix_dialog), (1, None, [], None))
            w.open_dialog()
            self.assertEqual((asked, w.message.text()), ([], sw.ADD_OPEN))
            w.say("")
            w.open_folder(info.root)
            self.assertEqual((w.scanner, len(calls), w.message.text()), (None, 1, sw.ADD_OPEN), "no folder is read while files may be copied")
            self.assertFalse(w.show_moment("P01", base.at(SUMMER, 9, 50)))
            self.assertEqual(self.said(w), f"{sw.NOT_SHOWN} {sw.ADD_OPEN}")
            self.assertFalse(view.is_out_of_date, "nothing was copied")
            self.closed(w, d)
            self.assertEqual((w.add_dialog, w.stale, len(calls), view.is_out_of_date), (None, False, 1, False))
            self.assertEqual(self.everything(w), [True] * 5)
            self.assertIsNot(self.press(w), d, "a dialog is used once")

        def test_enter_presses_it(self):
            w = self.add_window()
            w.activateWindow()
            w.add_btn.setFocus()
            QTest.keyClick(w.add_btn, Qt.Key.Key_Return)
            pump()
            self.assertEqual(len(self.dialogs), 1)

        def test_it_is_disabled_while_the_folder_is_read(self):
            info = self.made_up()
            gate = base.Gate(info)
            w = sw.StudyWindow(self.themes, folder=info.root, scan=gate, add_dialog=refuse_chooser)
            self.keep.append(w)
            w.show()
            self.assertTrue(gate.started.wait(30))
            pump()
            self.assertFalse(w.add_btn.isEnabled() or w.add_data())
            self.assertIn("Wait until the folder has been read.", w.add_btn.toolTip())
            gate.release.set()
            self.settle(w)
            self.assertTrue(w.add_btn.isEnabled())
            w._scan = again = base.Gate(info)
            w.open_folder(info.root)
            self.assertTrue(again.started.wait(30))
            self.assertFalse(w.add_btn.isEnabled() or w.add_data())
            again.release.set()
            self.settle(w)

        def test_it_is_disabled_while_a_job_a_question_or_the_fix_time_dialog_is_there(self):
            held = base.Held(result=moment.study_jobs.Comparison(moment.walk_table(), {}, "stamp"))
            w = self.add_window(compare=held)
            self.assertTrue(w.compare_values())
            call = self.started(held)
            self.assertFalse(w.add_btn.isEnabled() or w.add_data())
            self.assertIn("Wait until the work that runs is finished", w.add_btn.toolTip())
            call.release.set()
            self.settle(w)
            self.assertTrue(w.add_btn.isEnabled())

            seen: list = []

            def choose_style(parent, excel):
                seen.append((parent.add_btn.isEnabled(), parent.add_data(), "question about the export" in parent.add_btn.toolTip()))
                return None
            w = self.add_window(choose_style=choose_style)
            w.export_table()
            self.assertEqual(seen, [(False, False, True)])
            self.assertTrue(w.add_btn.isEnabled())

            w = self.add_window(fix_dialog=lambda info, p, parent: base.FakeFix(info, p, parent))
            self.assertTrue(w.fix_time())
            self.assertFalse(w.add_btn.isEnabled() or w.add_data())
            self.assertIn("Fix time", w.add_btn.toolTip())
            w.fix_dialog.changed.emit()
            w._scan = base.raises(StudyError("The folder is gone."))
            w.fix_dialog.reject()
            self.settle(w)
            self.assertTrue(w.stale)
            self.assertFalse(w.add_btn.isEnabled() or w.add_data())
            self.assertIn("A time change was saved or taken back", w.add_btn.toolTip())
            self.assertEqual(self.dialogs, [])

        def test_a_dialog_that_cannot_be_made_is_said(self):
            def broken(*_args):
                raise RuntimeError("made up")
            w = self.add_window(add_dialog=broken)
            with mock.patch.object(sw.traceback, "print_exc"):
                self.assertFalse(w.add_data())
            self.assertEqual(w.message.text(), "[!] The \"Add data\" window could not be opened (RuntimeError).")
            self.assertEqual((w.add_dialog, self.everything(w)), (None, [True] * 5))

        def test_time_changes_saved_elsewhere_are_read_before_anything_is_added(self):
            calls: list = []
            info = self.made_up()
            w = self.add_window(info, scan=base.returns(info, calls))
            study_corrections.add(info.root, "gps", SUMMER, "P01", 60, "made up")
            self.assertFalse(w.add_data(["C:/made up/walk.gpx"]))
            self.assertEqual(self.dialogs, [])
            self.settle(w)
            self.assertEqual(len(calls), 2)
            self.assertIn("\"Add data\" was not opened.", w.message.text())

        def test_the_program_s_own_dialog_is_the_add_data_dialog(self):
            info = self.made_up()
            w = self.study_window(info)
            self.assertTrue(w.add_data())
            d = w.add_dialog
            self.assertIsInstance(d, ad.AddDataDialog)
            self.assertEqual((d.folder, d.info, d.parent(), d.thememgr), (info.root, info, w, self.themes))
            self.assertTrue(d.isVisible())
            self.assertEqual(d.windowModality(), Qt.WindowModality.WindowModal)
            d.close_btn.click()
            pump()
            self.assertEqual((w.add_dialog, w.stale, w.add_btn.isEnabled()), (None, False, True))

    # -------------------------------------------------------------------------------------------------------------------------- after a copy
    class AfterACopy(Case):
        def test_from_the_first_copy_on_the_study_is_out_of_date_and_the_folder_is_read_when_the_dialog_closes(self):
            old = self.made_up()
            new = copy.deepcopy(old)
            gate = base.Gate(new)
            w = self.add_window(old)
            view = self.compare(w)
            d = self.press(w)
            w._scan = gate
            d.adding.emit()
            self.assertTrue(w.stale)
            self.old(w, sw.OUTDATED_ADDING)
            self.assertFalse(view.copy_btn.isEnabled() or view.save_btn.isEnabled())
            d.changed_files = True
            d.added.emit(report(("P02", SUMMER), files=3))
            self.old(w, sw.OUTDATED_ADDED)
            self.assertIn("files were added to the study", view.banner.text())
            self.assertNotIn("time change", view.banner.text())
            self.assertFalse(gate.started.is_set(), "not while the dialog is open: it reads the study itself")
            self.assertEqual(self.everything(w), [False] * 5)
            self.assertFalse(w.show_moment("P01", base.at(SUMMER, 9, 50)))
            d.reject()
            self.assertTrue(gate.started.wait(30))
            pump()
            self.assertTrue(w.is_scanning and w.stale)
            self.assertEqual(w.message.text(), "3 files were added to the study. Reading the study folder again, so that this is shown.")
            self.assertEqual(self.everything(w), [False] * 5)
            w.list.openRequested.emit()
            self.assertFalse(w.open_participant() or w.export_table() or w.fix_time() or w.compare_values() or w.add_data())
            self.assertEqual((self.factory.made, w.job, len(self.dialogs)), ([], None, 1))
            gate.release.set()
            self.settle(w)
            self.assertEqual((w.info, w.stale, w.current_participant().pid), (new, False, "P02"))
            self.assertEqual(w.message.text(), "3 files were added to the study.")
            self.assertEqual(self.everything(w), [True] * 5)
            self.old(w, sw.OUTDATED_ADDED)                       # a new reading alone does not bring new numbers
            self.assertIs(self.compare(w), view)
            self.assertFalse(view.is_out_of_date or view.banner.isVisible())

        def old(self, w, text: str) -> None:
            self.assertTrue(w.comparison.is_out_of_date)
            self.assertEqual(w.comparison.banner.text(), text)

        def test_the_first_participant_who_got_files_is_selected_else_the_selection_stays(self):
            cases = ((report(("P02", SUMMER), ("P01", SUMMER)), 2, "P02"),
                     (report(("P09", SUMMER)), 1, "P02"),                       # not among those read: the selection stays
                     (report(("P01", WINTER)), 1, "P02"),                       # that number on another day is not this participant
                     (report(files=1), 2, "P03"),                               # an air file belongs to nobody
                     (None, 1, "P02"))
            for found, selected, wanted in cases:
                w = self.add_window()
                self.select(w, selected)
                d = self.press(w)
                d.copies(found)
                self.closed(w, d)
                self.assertEqual((w.current_participant().pid, w.stale), (wanted, False), found)

        def test_a_participant_who_is_new_is_selected(self):
            old = self.made_up()
            new = copy.deepcopy(old)
            fourth = copy.deepcopy(new.participants[1])
            fourth.pid, fourth.folder = "P04", fourth.folder + " four"
            new.participants.append(fourth)
            w = self.add_window(old)
            d = self.press(w)
            w._scan = base.returns(new)
            d.copies(report(("P04", SUMMER)))
            d.copies(report(("P01", SUMMER), files=1))           # a second copy in the same dialog
            self.closed(w, d)
            self.assertEqual(w.current_participant().pid, "P04", "the first who got files")
            self.assertEqual(w.message.text(), "4 files were added to the study.")
            w.open_folder(new.root)
            self.select(w, 0)
            self.settle(w)
            self.assertEqual(w.current_participant().pid, "P01", "a later reading keeps what is selected")

        def test_what_is_said_after_a_copy_that_broke_off_was_stopped_or_left_files(self):
            for found, said in (((None,), sw.ADD_BROKE_OFF),
                                ((report(("P01", SUMMER), files=1), None), sw.ADD_BROKE_OFF),
                                ((report(("P01", SUMMER), files=1, cancelled=True),), "Adding was stopped. 1 file was added to the study."),
                                ((report(files=0, left=True),), f"[!] {sw.ADD_LEFT_BEHIND}"),
                                ((report(("P01", SUMMER), files=2, left=True),), f"[!] 2 files were added to the study. {sw.ADD_LEFT_BEHIND}")):
                calls: list = []
                info = self.made_up()
                w = self.add_window(info, scan=base.returns(info, calls))
                d = self.press(w)
                for each in found:
                    d.copies(each)
                self.closed(w, d)
                self.assertEqual((w.message.text(), len(calls), w.stale), (said, 2, False))

        def test_a_copy_that_adds_nothing_leaves_the_study_as_it_was(self):
            calls: list = []
            info = self.made_up()
            w = self.add_window(info, scan=base.returns(info, calls))
            view = self.compare(w)
            d = self.press(w)
            d.copies(report(files=0))
            self.assertTrue(w.stale, "until the dialog is closed")
            self.closed(w, d)
            self.assertEqual((len(calls), w.stale, w.add_dialog, w.message.text()), (1, False, None, ""))
            self.assertEqual(self.everything(w), [True] * 5)
            self.old(w, sw.OUTDATED_ADDING)                      # the mark is not taken back: the numbers are worked out again when asked for
            self.assertFalse(w.show_moment("P01", base.at(SUMMER, 9, 50)))
            self.assertIs(self.compare(w), view)
            self.assertFalse(view.is_out_of_date)

        def test_numbers_that_were_marked_before_keep_their_reason(self):
            w = self.add_window()
            view = self.compare(w)
            view.mark_out_of_date(sw.OUTDATED_DATA)
            d = self.press(w)
            d.copies(report(("P01", SUMMER)))
            self.old(w, sw.OUTDATED_DATA)
            self.closed(w, d)
            self.old(w, sw.OUTDATED_DATA)

        def test_a_reading_that_fails_or_is_cancelled_after_adding_leaves_everything_locked(self):
            for how in ("fails", "cancelled"):
                info = self.made_up(how)
                w = self.add_window(info)
                d = self.press(w)
                gate = base.Gate(info)
                w._scan = base.raises(StudyError("The folder is gone.")) if how == "fails" else gate
                d.copies(report(("P01", SUMMER)))
                d.reject()
                if how == "cancelled":
                    self.assertTrue(gate.started.wait(30))
                    pump()
                    w.cancel_btn.click()
                    gate.release.set()
                self.settle(w)
                self.assertTrue(w.stale, how)
                self.assertIs(w.info, info)
                self.assertEqual(self.everything(w), [False] * 5, how)
                self.assertIn(sw.STALE_ADDED, w.message.text(), how)
                self.assertIn("Files were added to the study folder", w.add_btn.toolTip())
                self.assertFalse(w.open_participant())
                self.assertEqual(w.message.text(), sw.STALE_ADDED, "Enter on the list says why nothing opens")
                self.assertFalse(w.export_table() or w.fix_time() or w.compare_values() or w.add_data())
                drop(w, "C:/made up/walk.gpx")
                self.assertEqual(w.message.text(), f"[!] Nothing was added. {sw.STALE_ADDED}")
                self.assertEqual((self.factory.made, len(self.dialogs)), ([], 1))
                w._scan = base.returns(info)
                w.open_folder(info.root)
                self.settle(w)
                self.assertEqual((w.stale, self.everything(w)), (False, [True] * 5), how)
                self.dialogs.clear()

        def test_a_viewer_that_still_loads_is_stopped_when_copying_begins(self):
            for adds in (True, False):
                w = self.add_window()
                self.open_and_wait(w)
                first = self.factory.made[0]
                d = self.press(w)
                self.assertIsNotNone(w.launcher, "opening the dialog stops nothing")
                d.adding.emit()
                self.assertIn(("loading closed", "viewer 1"), self.factory.log)
                self.assertIsNone(w.launcher)
                first.finish()                                   # it had read everything before it was stopped
                self.assertFalse(first.made_window.isVisible())
                self.assertEqual(first.made_window.gpx, [])
                if adds:
                    d.copies(report(("P01", SUMMER)))
                self.closed(w, d)
                said = f"3 files were added to the study. {sw.STOPPED_ADDING}" if adds else sw.STOPPED_ADDING
                self.assertEqual((w.message.text(), w.stale), (said, False))
                self.open_and_wait(w)
                self.assertEqual(len(self.factory.made), 2)

        def test_a_moment_that_still_loads_is_stopped_and_said_where_it_was_asked(self):
            w = self.add_window()
            self.compare(w)
            self.ask(w, "P01")
            self.settle(w)
            self.assertEqual(len(self.factory.made), 1)
            d = self.press(w)
            d.adding.emit()
            self.assertIsNone(w.launcher)
            self.assertEqual(self.said(w), sw.STOPPED_ADDING)
            self.closed(w, d)

        def test_a_viewer_that_is_open_is_to_be_opened_again(self):
            w = self.add_window()
            self.open_and_wait(w)
            self.factory.made[0].finish()
            d = self.press(w)
            d.copies(report(("P01", SUMMER)))
            d.reject()
            self.assertIn(sw.OPEN_AGAIN, w.message.text())
            self.settle(w)
            self.assertEqual(w.message.text(), f"3 files were added to the study. {sw.OPEN_AGAIN}")
            self.assertTrue(self.factory.made[0].made_window.isVisible(), "it stays as it is")
            d = self.press(w)
            self.closed(w, d)
            self.assertTrue(self.factory.made[0].made_window.isVisible())

        def test_closing_the_window_closes_the_dialog_and_reads_nothing(self):
            for copied in (True, False):
                calls: list = []
                info = self.made_up()
                w = self.add_window(info, scan=base.returns(info, calls))
                d = self.press(w)
                if copied:
                    d.copies(report(("P01", SUMMER)))
                self.assertTrue(w.close())
                pump()
                self.assertEqual((w.add_dialog, w.scanner, len(calls), w.stale), (None, None, 1, copied))
                w.show()
                self.assertEqual(self.everything(w), [not copied] * 5)

        def test_what_an_earlier_dialog_still_says_changes_nothing(self):
            w = self.add_window()
            with mock.patch.object(FakeAdd, "deleteLater"):
                first = self.press(w)
                self.closed(w, first)
                second = self.press(w)
                first.adding.emit()
                first.added.emit(report(("P01", SUMMER)))
                first.finished.emit(0)
                self.assertEqual((w.stale, w.add_dialog), (False, second))
                self.closed(w, second)
                first.adding.emit()
                self.assertEqual((w.stale, self.everything(w)), (False, [True] * 5))

    # -------------------------------------------------------------------------------------------------------------------------- dropped files
    class Dropping(Case):
        def test_every_part_of_the_window_hands_a_drop_to_the_window(self):
            w = self.add_window()
            self.assertTrue(w.acceptDrops())
            parts = [c for c in w.findChildren(QWidget) if not c.isWindow()]
            self.assertIn(w.findings.viewport(), parts)
            self.assertEqual([c for c in parts if c.acceptDrops()], [])
            gpx = str(base.fresh("walk.gpx"))
            for part in (w.findings.viewport(), w.list.viewport(), w.timeline, w.open_btn, w.folder_label):
                at = part.mapTo(w, QPoint(part.width() // 2, part.height() // 2))
                data = mime_of(gpx)
                events = drag_events(data, at=at)
                for ev in events:                                 # to the window as the system gives them to it: Qt looks for the part below the pointer
                    QApplication.sendEvent(w.windowHandle(), ev)
                pump()
                self.assertEqual(len(self.dialogs), 1, part)
                self.assertEqual([os.path.normpath(p) for p in self.dialogs[0].paths], [gpx], part)
                self.closed(w, self.dialogs.pop())

        def test_dropped_files_and_folders_open_the_dialog_with_them_and_are_taken_as_a_copy(self):
            info = self.made_up()
            w = self.add_window(info)
            things = [str(base.fresh("a export.zip")), str(base.fresh("a folder"))]
            events = drop(w, *things)
            for ev in events:
                self.assertTrue(ev.isAccepted(), ev.type())
                self.assertEqual(ev.dropAction(), Qt.DropAction.CopyAction, "never a move")
            d, = self.dialogs
            self.assertEqual(d.given[:3], (info.root, info, w))
            self.assertEqual([os.path.normpath(p) for p in d.given[3]], things)
            self.closed(w, d)

        def test_what_can_only_be_moved_and_what_is_no_file_is_not_taken(self):
            w = self.add_window()
            words = QMimeData()
            words.setText("just words")
            text_only = drag_events(words)
            for ev in text_only:
                QApplication.sendEvent(w, ev)
            for events in (drop(w, "C:/made up/walk.gpx", actions=Qt.DropAction.MoveAction),
                           drop(w, "C:/made up/walk.gpx", actions=Qt.DropAction.LinkAction), text_only):
                for ev in events:
                    self.assertFalse(ev.isAccepted(), ev.type())
            self.assertEqual((self.dialogs, w.message.text()), ([], ""))

        def test_web_addresses_and_network_paths_are_refused_in_plain_words(self):
            w = self.add_window()
            web = QUrl("https://example.invalid/walk.gpx")
            network = QUrl("file://no-such-server.invalid/share/walk.gpx")
            for things in ((web,), (network,), (web, network)):
                w.say("")
                drop(w, *things)
                self.assertEqual((self.dialogs, w.message.text()), ([], sw.DROP_REFUSED), things)
            self.assertTrue(w.message.isVisible())
            here = str(base.fresh("walk.gpx"))
            drop(w, web, here)
            d, = self.dialogs
            self.assertEqual(len(d.paths), 2, "the dialog lists what it cannot take, with the reason")
            self.closed(w, d)

        def test_without_a_study_a_drop_chooses_nothing(self):
            calls: list = []
            asked: list = []
            w = self.add_window(None, folder=None, scan=base.returns(self.made_up(), calls), choose_folder=lambda *a: asked.append(a) or "")
            folder = new_folder("dropped")
            for things in ((folder,), (folder / "walk.gpx",), (folder, folder / "walk.gpx")):
                w.say("")
                events = drop(w, *things)
                self.assertTrue(events[-1].isAccepted())
                self.assertEqual(w.message.text(), sw.DROP_NEEDS_FOLDER)
            self.assertIn("A dropped folder does not choose the study folder.", sw.DROP_NEEDS_FOLDER)
            self.assertEqual((calls, asked, self.dialogs, w.info, w.new_folder, w.scanner, w.folder_label.text()), ([], [], [], None, "", None, ""))
            self.assertIs(w.stack.currentWidget(), w.empty)

        def test_a_drop_while_something_else_runs_says_why_nothing_was_added(self):
            info = self.made_up()
            gate = base.Gate(info)
            w = sw.StudyWindow(self.themes, folder=info.root, scan=gate, add_dialog=refuse_chooser)
            self.keep.append(w)
            w.show()
            self.assertTrue(gate.started.wait(30))
            pump()
            drop(w, "C:/made up/walk.gpx")
            self.assertEqual(w.message.text(), "[!] Nothing was added. Wait until the folder has been read.")
            gate.release.set()
            self.settle(w)
            held = base.Held(result=moment.study_jobs.Comparison(moment.walk_table(), {}, "stamp"))
            w = self.add_window(compare=held)
            w.compare_values()
            call = self.started(held)
            drop(w, "C:/made up/walk.gpx")
            self.assertEqual(w.message.text(), "[!] Nothing was added. Wait until the work that runs is finished, or cancel it.")
            self.assertEqual(self.dialogs, [])
            call.release.set()
            self.settle(w)

        def test_a_drop_while_the_dialog_is_open_goes_to_the_dialog(self):
            w = self.add_window()
            d = self.press(w)
            drop(w, "C:/made up/walk.gpx")
            self.assertEqual((len(self.dialogs), [os.path.normpath(p) for p in d.paths]), (1, [os.path.normpath("C:/made up/walk.gpx")]))
            self.closed(w, d)

        def test_a_drop_that_the_dialog_cannot_take_just_now_is_said(self):
            w = self.add_window()
            d = self.press(w)
            with mock.patch.object(d, "add_paths", return_value=False):          # as while files are being copied
                self.assertFalse(w.drop_files(["C:/made up/walk.gpx"]))
            self.assertEqual(w.message.text(), "[!] Nothing was added: files are being copied just now. Drop them again when that is finished.")
            self.closed(w, d)

        def test_what_was_added_is_still_said_when_the_folder_cannot_be_read_afterwards(self):
            for how in ("fails", "cancelled"):
                info = self.made_up(f"said {how}")
                w = self.add_window(info)
                d = self.press(w)
                gate = base.Gate(info)
                w._scan = base.raises(StudyError("The folder is gone.")) if how == "fails" else gate
                d.copies(report(("P01", SUMMER), files=2, left=True))
                d.reject()
                if how == "cancelled":
                    self.assertTrue(gate.started.wait(30))
                    pump()
                    w.cancel_btn.click()
                    gate.release.set()
                self.settle(w)
                said = w.message.text()
                self.assertIn("2 files were added to the study.", said, how)
                self.assertIn(sw.ADD_LEFT_BEHIND, said, how)
                self.assertIn(sw.STALE_ADDED, said, how)
                w._scan = base.returns(info)
                w.open_folder(info.root)
                self.settle(w)
                self.assertNotIn("were added", w.message.text(), "said once")
                self.dialogs.clear()

        def test_a_closed_window_takes_nothing(self):
            w = self.add_window()
            w.close()
            for ev in drop(w, "C:/made up/walk.gpx"):
                self.assertFalse(ev.isAccepted())
            self.assertEqual(self.dialogs, [])

        def test_the_words_of_the_window_about_adding_are_plain(self):
            texts = [getattr(sw, name) for name in ("ADD_OPEN", "STALE_ADDED", "STOPPED_ADDING", "OUTDATED_ADDING", "OUTDATED_ADDED", "ADD_BROKE_OFF",
                                                    "ADD_LEFT_BEHIND", "NEW_FOLDER_TEXT", "NEW_FOLDER_SAID", "STILL_EMPTY", "DROP_REFUSED",
                                                    "DROP_NEEDS_FOLDER", "UNREAD_TEXT", "EMPTY_TEXT")]
            self.assertEqual(contract.check_banned_words(texts), [])
            for text in texts:
                for jargon in ("UTC", "offset", "JSON", "timestamp", "Traceback", "scan"):
                    self.assertNotIn(jargon, text, text)

    # -------------------------------------------------------------------------------------------------------------------------- a folder with nothing in it
    class AFolderWithNothingYet(Case):
        """The real reading of the folder; the study shown before is a made-up one."""

        def reading(self, w, folder) -> None:
            w._scan = study_scan.scan_study
            w.open_folder(str(folder))
            self.settle(w)

        def test_it_is_shown_as_the_start_of_a_study_and_can_receive_files(self):
            ini = base.fresh("new study.ini")
            info = self.made_up()
            asked: list = []
            w = self.add_window(info, settings=ini, choose_folder=lambda parent, start: asked.append(start) or "")
            self.compare(w)
            view = w.comparison
            failed: list = []
            w.studyFailed.connect(failed.append)
            empty = new_folder("brand new")
            before = ss.snapshot(empty)
            self.reading(w, empty)
            self.assertEqual((w.info, w.new_folder, w.stale), (None, str(empty), False))
            self.assertIs(w.stack.currentWidget(), w.empty)
            self.assertEqual((w.empty.text(), w.message.text()), (sw.NEW_FOLDER_TEXT, sw.NEW_FOLDER_SAID))
            self.assertEqual((w.folder_label.text(), w.windowTitle()), (str(empty), "GazeWake - study - study"))
            self.assertEqual((w.list.topLevelItemCount(), w.title.text(), w.comparison, moment.closed_away(view)), (0, "", None, True))
            self.assertEqual(self.everything(w), [False, False, False, False, True])
            self.assertIn("Start a new study in this folder", w.add_btn.toolTip())
            self.assertEqual(len(failed), 1)
            self.assertEqual(w.saved_folder(), os.path.abspath(info.root), "a folder without data is not the one opened at the next start")
            w.open_dialog()
            self.assertEqual(asked, [str(empty)])
            d = self.press(w)
            self.assertEqual(d.given, (str(empty), None, w, []))
            self.closed(w, d)
            self.assertEqual((w.new_folder, w.add_btn.isEnabled(), w.stale), (str(empty), True, False))
            self.assertEqual(ss.snapshot(empty), before, "nothing was written")
            drop(w, "C:/made up/walk.gpx")
            self.assertEqual(self.dialogs[-1].given[:2], (str(empty), None))
            self.closed(w, self.dialogs[-1])
            for size in (sw.MIN_SIZE, (895, 432)):
                w.resize(*size)
                pump()
                pump()
                self.assertEqual((w.width(), w.height()), size)
                self.assertGreaterEqual(w.empty.height(), w.empty.heightForWidth(w.empty.width()), (size, "the text is cut"))

        def test_a_folder_that_cannot_be_used_or_a_cancelled_reading_leaves_it(self):
            empty = new_folder("stays")
            w = self.add_window(folder=None)
            self.reading(w, empty)
            other = new_folder("notes only")
            (other / "notes.txt").write_bytes(b"made up")
            self.reading(w, other)
            self.assertEqual((w.info, w.new_folder, w.folder_label.text()), (None, str(empty), str(empty)))
            for part in ("[!] This folder cannot be used", "No study data was found", "The folder chosen before, which holds no data yet, is still open."):
                self.assertIn(part, w.message.text())
            self.assertTrue(w.add_btn.isEnabled())
            gate = base.Gate(None)
            w._scan = gate
            w.open_folder(str(other))
            self.assertTrue(gate.started.wait(30))
            pump()
            self.assertFalse(w.add_btn.isEnabled())
            w.cancel_btn.click()
            gate.release.set()
            self.settle(w)
            self.assertEqual((w.new_folder, w.empty.text(), w.add_btn.isEnabled()), (str(empty), sw.NEW_FOLDER_TEXT, True))
            study = self.made_up("found")
            w._scan = base.returns(study)
            w.open_folder(study.root)
            self.settle(w)
            self.assertEqual((w.info, w.new_folder, self.everything(w)), (study, "", [True] * 5))

        def test_a_folder_that_is_neither_a_study_nor_empty_is_not_offered(self):
            other = new_folder("something else")
            (other / "notes.txt").write_bytes(b"made up")
            w = self.add_window(folder=None)
            self.reading(w, other)
            self.assertEqual((w.info, w.new_folder, w.add_btn.isEnabled()), (None, "", False))
            self.assertIn("[!] This folder cannot be used", w.message.text())
            drop(w, "C:/made up/walk.gpx")
            self.assertEqual((w.message.text(), self.dialogs), (sw.DROP_NEEDS_FOLDER, []))

        def test_a_folder_that_got_files_and_was_not_read_is_not_called_empty(self):
            for how in ("the reading fails", "the reading is cancelled", "the window is closed"):
                empty = new_folder(how)
                w = self.add_window(folder=None)
                self.reading(w, empty)
                d = self.press(w)
                gate = base.Gate(None)
                w._scan = base.raises(StudyError("The folder is gone.")) if how == "the reading fails" else gate
                d.copies(report(("P01", D1)))
                if how == "the window is closed":
                    self.assertTrue(w.close())
                    pump()
                    w.show()
                    pump()
                    self.assertFalse(gate.started.is_set(), "nothing is read in a closed window")
                else:
                    d.reject()
                if how == "the reading is cancelled":
                    self.assertTrue(gate.started.wait(30))
                    pump()
                    w.cancel_btn.click()
                    gate.release.set()
                self.settle(w)
                self.assertEqual((w.new_folder, w.stale, w.empty.text()), (str(empty), True, sw.UNREAD_TEXT), how)
                self.assertNotIn("holds no", w.empty.text() + w.message.text(), how)
                self.assertNotIn("No walk data", w.message.text(), how)
                self.assertIn(sw.STALE_ADDED, w.message.text(), how)
                self.assertEqual(self.everything(w), [False] * 5, how)
                for size in (sw.MIN_SIZE, (895, 432)):
                    w.resize(*size)
                    pump()
                    pump()
                    self.assertEqual((w.width(), w.height()), size, how)
                    self.assertGreaterEqual(w.empty.height(), w.empty.heightForWidth(w.empty.width()), (how, size, "the text is cut"))
                self.reading(w, empty)                            # nothing was really copied here: it is the start of a study again
                self.assertEqual((w.stale, w.empty.text(), w.add_btn.isEnabled()), (False, sw.NEW_FOLDER_TEXT, True), how)

        def test_after_a_weather_table_alone_it_still_holds_no_walk_data(self):
            empty = new_folder("weather first")
            w = self.add_window(folder=None)
            self.reading(w, empty)
            d = self.press(w)
            table = empty / "_gazewake" / "weather" / "station.csv"
            table.parent.mkdir(parents=True)
            table.write_bytes(downloads.weather_bytes())
            d.copies(report(files=1))
            self.closed(w, d)
            self.assertEqual((w.info, w.new_folder, w.stale), (None, str(empty), False))
            self.assertEqual(w.message.text(), f"1 file was added to the study. {sw.STILL_EMPTY}")
            self.assertTrue(w.add_btn.isEnabled())

    # -------------------------------------------------------------------------------------------------------------------------- the real dialog and copy
    class RealCase(base.RealStudy):
        """A made-up study on disk with the real reading, the real "Add data" dialog and the real copying."""

        def setUp(self):
            super().setUp()
            no_file_dialogs(self)
            sa._CACHE.clear()
            self.addCleanup(sa._CACHE.clear)
            self.downloads = base.fresh("downloads")
            self.downloads.mkdir()
            self.addCleanup(lambda: self.wait_for(lambda: not workers(), "the workers of the dialog to end"))

        def tidy(self):
            shut_add_dialogs(self)
            super().tidy()

        def factory_with(self, **options):
            """The real dialog, with something of it replaced."""
            def make(folder, info, parent, paths):
                return ad.AddDataDialog(folder, info, parent, paths, choose_files=refuse_chooser, choose_folder=refuse_chooser, **options)
            return make

        def idle(self, d) -> None:
            self.wait_for(lambda: not d.busy, "the dialog")
            pump()

        def two_people(self):
            """P01 is complete; P02 (walk 13:30) lacks the eye export and the wristband tables, which lie among the downloads."""
            ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01", "10:00"), ss.Person("P02", "13:30", eye=False, wrist="none")])])
            start = downloads.at("13:30")
            export = self.downloads / "a_eye.zip"
            export.write_bytes(downloads.export_bytes("synthetic-recording-new", start + 30))
            bands = self.downloads / "band"
            bands.mkdir()
            for name, data in downloads.wrist_tables("band-P02", start).items():
                (bands / name).write_bytes(data)
            return export, bands

        def files_below(self, root) -> set:
            return {name.replace(os.sep, "/") for name, entry in ss.snapshot(root).items() if entry[0] == "file"}

        def assert_nothing_changed(self, before: dict) -> None:
            after = ss.snapshot(self.root)
            for name, entry in before.items():
                self.assertIn(name, after, f"{name} vanished")
                if entry[0] == "file" and not name.startswith("_gazewake"):
                    self.assertEqual(after[name], entry, f"{name} was changed")

    class WithTheRealDialog(RealCase):
        def held_in_the_second_item(self):
            """The dialog is copying the wristband tables; the eye export is in the study already."""
            export, bands = self.two_people()
            held = of_dialog.HeldCopy("step-counts")
            self.addCleanup(held.release.set)
            w = self.study(add_dialog=self.factory_with(copy=held))
            before = ss.snapshot(self.root)
            self.assertTrue(w.drop_files([str(export), str(bands)]))
            d = w.add_dialog
            self.idle(d)
            self.assertEqual([(r.item.kind, r.status, r.pid) for r in d._rows], [("eye", sa.READY, "P02"), ("wrist", sa.READY, "P02")])
            self.assertFalse(w.stale)
            d.add_btn.click()
            self.wait_for(held.inside.is_set, "the copy")
            pump()
            return w, d, held, before

        def test_in_the_middle_of_a_copy_everything_is_locked_and_afterwards_the_folder_is_read(self):
            w, d, held, before = self.held_in_the_second_item()
            self.assertTrue(w.stale)
            self.assertEqual([b.isEnabled() for b in (w.participant_btn, w.fix_btn, w.export_btn, w.compare_btn, w.add_btn)], [False] * 5)
            self.assertFalse(w.open_participant() or w.export_table() or w.compare_values() or w.fix_time() or w.add_data())
            w.open_folder(str(self.root))
            self.assertIsNone(w.scanner)
            self.assertFalse(w.drop_files([str(self.downloads)]), "the dialog takes nothing while it copies")
            held.release.set()
            self.idle(d)
            self.assertIsNone(w.scanner, "the folder is read when the dialog is closed")
            self.assertTrue(w.stale)
            d.close_btn.click()
            self.settle(w)
            self.assertEqual((w.stale, w.current_participant().pid), (False, "P02"))
            self.assertEqual(w.message.text(), "4 files were added to the study.")
            self.assertEqual({s: w.current_participant().sources[s].status != "missing" for s in ("eye", "gps", "wrist")},
                             {"eye": True, "gps": True, "wrist": True})
            self.assert_nothing_changed(before)

        def test_a_stopped_copy_is_read_again(self):
            w, d, _held, before = self.held_in_the_second_item()
            had = self.files_below(self.root)                    # the export, perhaps with the temporary file of the table that is being copied
            d.cancel_btn.click()
            self.idle(d)
            self.assertTrue(d.report.cancelled)
            d.close_btn.click()
            self.settle(w)
            self.assertEqual((w.stale, w.current_participant().pid), (False, "P02"))
            self.assertEqual(w.message.text(), "Adding was stopped. 1 file was added to the study.")
            self.assertEqual(w.current_participant().sources["wrist"].status, "missing", "an item is added completely or not at all")
            now = self.files_below(self.root)
            self.assertEqual([n for n in now | had if "~$" in n and n in now], [])
            self.assertEqual(len([n for n in now if n.endswith("a_eye.zip")]), 1)
            self.assert_nothing_changed(before)

        def test_closing_the_study_window_in_the_middle_of_a_copy_leaves_no_unfinished_file(self):
            w, d, _held, before = self.held_in_the_second_item()
            self.assertTrue(w.close())
            self.assertEqual((w.add_dialog, w.scanner, w.stale), (None, None, True))
            self.assertFalse(d.isVisible())
            self.assertFalse(d.busy)
            self.wait_for(lambda: not workers(), "the copy to end")
            now = self.files_below(self.root)
            self.assertEqual([n for n in now if "~$" in n or n.endswith(".csv") and "band-P02" in n], [])
            self.assertEqual(len([n for n in now if n.endswith("a_eye.zip")]), 1, "a finished file stays")
            self.assertFalse(w.is_scanning, "nothing is read in a closed window")
            self.assert_nothing_changed(before)

        def test_files_that_could_not_be_taken_back_are_read_and_said(self):
            _export, bands = self.two_people()
            w = self.study(add_dialog=self.factory_with())
            w.drop_files([str(bands)])
            d = w.add_dialog
            self.idle(d)
            row, = d._rows
            self.assertEqual((row.status, len(row.files)), (sa.READY, 3))
            real_remove, real_publish, study = os.remove, sa._publish, str(self.root)
            named: list = []

            def publish(temporary, target, sha, job):             # a file of that name appears just before the third copy gets its name
                named.append(target)
                if len(named) == 3:
                    Path(target).write_bytes(b"another program put this here")
                return real_publish(temporary, target, sha, job)

            def stubborn(path, *args, **kwargs):                  # ... and another program holds the two that were finished
                if str(path).startswith(study) and str(path).endswith(".csv"):
                    raise PermissionError("made up: another program holds the file")
                return real_remove(path, *args, **kwargs)
            with mock.patch.object(sa, "_publish", publish), mock.patch.object(os, "remove", stubborn):
                d.add_btn.click()
                self.idle(d)
            self.assertEqual((d.report.files_added, d.report.left_behind, d.changed_files), (0, True, True))
            d.close_btn.click()
            self.settle(w)
            self.assertEqual((w.stale, w.message.text()), (False, f"[!] {sw.ADD_LEFT_BEHIND}"))
            self.assertEqual(len([n for n in self.files_below(self.root) if "band-P02" in n]), 3, "two that stayed and the other program's")
            self.assertEqual([n for n in self.files_below(self.root) if "~$" in n], [])

        def test_a_file_that_is_gone_when_the_copy_begins_changes_nothing(self):
            export, _bands = self.two_people()
            w = self.study(add_dialog=self.factory_with())
            shown = w.info
            w.drop_files([str(export)])
            d = w.add_dialog
            self.idle(d)
            export.unlink()
            before = ss.snapshot(self.root)
            d.add_btn.click()
            self.idle(d)
            d.close_btn.click()
            pump()
            self.assertEqual((w.info, w.scanner, w.stale, w.add_btn.isEnabled()), (shown, None, False, True))
            self.assertEqual(ss.snapshot(self.root), before)

    # -------------------------------------------------------------------------------------------------------------------------- the whole way
    class TheWholeWay(RealCase):
        def source_study(self, root, people):
            """A made-up study with everything in it, from which the files of some participants are then taken as "downloads"."""
            built = ss.build_study(root, [ss.Day(ss.DAY1, [ss.Person(name, clock, walk_min=4) for name, clock in people])], full_zip=True,
                                   data_folder="Study_Data")
            base.own_temperatures(built.air[D1])
            return built

        def take_out(self, truth) -> list:
            """Move the files of one participant among the downloads, as three downloads, and remove the participant's folder."""
            export = Path(shutil.move(str(truth.zip_path), str(self.downloads / truth.zip_path.name)))
            track = Path(shutil.move(str(truth.gpx_path), str(self.downloads / truth.gpx_path.name)))
            bands = Path(shutil.move(str(truth.folder / "Empatica"), str(self.downloads / "wristband download")))
            self.assertEqual([p for p in truth.folder.rglob("*") if p.is_file()], [])
            shutil.rmtree(truth.folder)                          # the empty folders of the made-up participant, in the test's own temporary folder
            return [export, track, bands]

        @unittest.skipUnless(base.HAVE_AV, "PyAV is needed to make the clip that the viewer plays")
        def test_downloads_of_a_new_participant_are_added_and_then_opened_compared_and_exported(self):
            built = self.source_study(self.root, (("P01", "10:00"), ("P02", "13:30"), ("P03", "15:30")))
            truth = built.person("P03")
            self.real_export(truth, 30)
            full = study_scan.scan_study(str(self.root))
            self.assertEqual([(p.pid, p.findings) for p in full.participants if p.pid == "P03"], [("P03", [])], "the made-up files are good ones")
            dropped = self.take_out(truth)
            their_bytes = {str(p.relative_to(self.downloads)): p.read_bytes() for p in self.downloads.rglob("*") if p.is_file()}
            self.assertEqual(len(their_bytes), 5)
            source = ss.snapshot(self.downloads)
            saved = base.fresh("exported")
            saved.mkdir()
            w = self.study(choose_style=lambda parent, excel: "standard", choose_save=lambda parent, start: str(saved / "table.csv"))
            self.assertEqual([p.pid for p in w.info.participants], ["P01", "P02"])
            w.compare_btn.click()
            self.settle(w)
            view = w.comparison
            self.assertEqual([p.pid for p in view.table.participants], ["P01", "P02"])
            before = ss.snapshot(self.root)

            events = drop(w, *dropped)
            self.assertEqual({ev.dropAction() for ev in events}, {Qt.DropAction.CopyAction})
            d = w.add_dialog
            self.assertIsInstance(d, ad.AddDataDialog, w.message.text())
            self.idle(d)
            self.assertEqual(sorted((r.item.kind, r.status, r.pid, r.day) for r in d._rows),
                             [("eye", sa.READY, "P03", D1), ("gps", sa.READY, "P03", D1), ("wrist", sa.READY, "P03", D1)])
            self.assertEqual((d.add_btn.text(), d.add_btn.isEnabled()), ("Add 5 files", True))
            self.assertEqual((ss.snapshot(self.root), w.stale), (before, False), "nothing happens before it is confirmed")
            d.add_btn.click()
            self.idle(d)
            self.assertEqual((d.report.files_added, d.report.not_added), (5, []))
            self.assertTrue(w.stale and view.is_out_of_date)
            self.assertEqual(view.banner.text(), sw.OUTDATED_ADDED)
            d.close_btn.click()
            self.settle(w)

            self.assertEqual((w.stale, w.message.text()), (False, "5 files were added to the study."))
            self.assertEqual([p.pid for p in w.info.participants], ["P01", "P02", "P03"])
            new = w.current_participant()
            self.assertEqual((new.pid, new.day, new.findings), ("P03", D1, []))
            self.assertEqual({s: new.sources[s].status for s in SOURCES}, {s: "ok" for s in SOURCES})
            self.assertIn("No problems were found for this participant.", w.findings.toPlainText())
            self.assert_nothing_changed(before)
            appeared = self.files_below(self.root) - {n.replace(os.sep, "/") for n, e in before.items() if e[0] == "file"}
            home = "Study_Data/310304/P03"
            self.assertEqual(len(appeared), 5, appeared)
            self.assertEqual(sorted(n.rsplit("/", 1)[0] for n in appeared),
                             [f"{home}/empatica"] * 3 + [f"{home}/eyetracker", f"{home}/gps"])
            self.assertEqual({n.rsplit("/", 1)[1]: (self.root / n).read_bytes() for n in appeared},
                             {Path(name).name: data for name, data in their_bytes.items()})
            self.assertEqual(ss.snapshot(self.downloads), source, "the downloads are as they were")

            data_files = base.outside_own_folder(ss.snapshot(self.root))
            shown = self.opened(w, 2)
            self.assert_shows_the_true_times(shown, truth)
            self.wait_for(lambda: "viewer window" in w.message.text(), "the message")
            self.assertEqual(w.message.text(), "P03 - 4 Mar 2031 is open in the viewer window.")
            self.assertTrue(w.close_viewer())

            w.compare_btn.click()
            self.settle(w)
            self.assertIs(w.comparison, view)
            self.wait_for(lambda: not view.working, "the numbers")
            self.assertFalse(view.is_out_of_date)
            self.assertEqual([p.pid for p in view.table.participants], ["P01", "P02", "P03"])
            self.assertEqual(view.people, ["P01", "P02", "P03"])

            w.export_btn.click()
            self.settle(w)
            self.assertIn("The table was saved", w.message.text())
            with open(saved / "table.csv", encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
            count = {pid: sum(r["participant"] == pid for r in rows) for pid in ("P01", "P02", "P03")}
            self.assertGreater(count["P03"], 4)
            self.assertEqual(count["P03"], count["P01"], "walks of the same length")
            walk = [r for r in rows if r["participant"] == "P03" and r["phase"] == "walk"]
            self.assertEqual(float(walk[0]["emp_hr_bpm"]), base.true_heart_rate(truth, truth.start_s - truth.start_s % 60))
            self.assertIn("P03", (saved / "table_notes.txt").read_text(encoding="utf-8"))
            self.assertEqual(base.outside_own_folder(ss.snapshot(self.root)), data_files, "opening, comparing and exporting change no data file")

        def test_a_new_study_is_started_from_downloads_in_an_empty_folder(self):
            built = self.source_study(new_folder("elsewhere"), (("P01", "10:00"),))
            truth = built.person("P01")
            things = self.take_out(truth)
            for source in (built.air[D1], built.weather):
                things.append(Path(shutil.move(str(source), str(self.downloads / source.name))))
            ini = base.fresh("new study.ini")
            w = sw.StudyWindow(self.themes, settings_path=str(ini), folder=str(self.root))
            self.keep.append(w)
            w.show()
            self.settle(w)
            self.assertEqual((w.info, w.new_folder, w.message.text()), (None, str(self.root), sw.NEW_FOLDER_SAID))
            w.add_btn.click()
            d = w.add_dialog
            self.assertEqual((d.info, d.folder), (None, str(self.root)))
            drop(d, *things)
            self.idle(d)
            self.assertEqual(sorted((r.item.kind, r.status, r.pid) for r in d._rows),
                             [("air", sa.READY, None), ("eye", sa.READY, "P01"), ("gps", sa.READY, "P01"), ("weather", sa.READY, None),
                              ("wrist", sa.READY, "P01")])
            d.add_btn.click()
            self.idle(d)
            d.close_btn.click()
            self.settle(w)
            self.assertIsNotNone(w.info, w.message.text())
            self.assertEqual((w.new_folder, w.stale, w.message.text()), ("", False, "7 files were added to the study."))
            self.assertEqual([(p.pid, p.day, p.findings) for p in w.info.participants], [("P01", D1, [])])
            self.assertEqual(w.current_participant().pid, "P01")
            self.assertIs(w.stack.currentWidget(), w.splitter)
            self.assertEqual(QSettings(str(ini), QSettings.Format.IniFormat).value(sw.SETTINGS_KEY), str(self.root))
            self.assertTrue(w.add_btn.isEnabled() and w.compare_btn.isEnabled() and w.participant_btn.isEnabled())

        def test_the_air_table_of_a_day_alone_gives_a_study_without_participants_that_can_grow(self):
            air = self.downloads / "day.csv"
            air.write_bytes(downloads.air_bytes())
            w = sw.StudyWindow(self.themes, folder=str(self.root))
            self.keep.append(w)
            w.show()
            self.settle(w)
            w.drop_files([str(air)])
            d = w.add_dialog
            self.idle(d)
            d.add_btn.click()
            self.idle(d)
            d.close_btn.click()
            self.settle(w)
            self.assertIsNotNone(w.info, w.message.text())
            self.assertEqual((w.info.participants, w.new_folder, w.message.text()), ([], "", "1 file was added to the study."))
            self.assertTrue(w.add_btn.isEnabled())
            self.assertFalse(w.compare_btn.isEnabled() or w.export_btn.isEnabled())


if __name__ == "__main__":
    unittest.main()
