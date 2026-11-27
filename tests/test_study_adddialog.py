"""The "Add data" dialog (gazewake_qt/study_adddialog.py). The study folders and the downloads are made up while the tests run (study_synthetic.py,
test_study_add.py, days in 2031). Recognising, planning and copying are the real ones of study_add, on the dialog's worker thread; a stand-in only holds one of
them back, or makes it fail, where a test needs that. The study scan judges what was added.

Qt runs on the offscreen platform only: no window is ever shown on the real desktop, no real mouse or key input is sent to the system (events are made here and
handed to widgets of this process) and no file dialog is opened: the two choosers are replaced, and Qt's own are made to fail if anything asks them.

Run (default Python: the rules about the files run, the Qt tests skip):   python -I -B -X utf8 tests/test_study_adddialog.py
Run (the virtual environment of the desktop app, everything):             <venv>/Scripts/python.exe -I -B -X utf8 tests/test_study_adddialog.py
"""
import ast
import os
import sys
import threading
import time
import tempfile
import unittest
import warnings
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

import contract  # noqa: E402
import study_synthetic as ss  # noqa: E402
import test_study_add as base  # noqa: E402
from gazewake_qt import study_add as sa  # noqa: E402
from gazewake_qt import study_corrections, study_scan  # noqa: E402
from gazewake_qt.study_model import StudyError  # noqa: E402

D1 = "2031-03-04"
MODULE = ROOT / "gazewake_qt" / "study_adddialog.py"
STATE: dict = {}


def setUpModule():
    STATE["tmp"] = tempfile.TemporaryDirectory(prefix="gw_study_adddialog_")
    STATE["env"] = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(Path(STATE["tmp"].name) / "home"), "GAZEWAKE_QT_SCREEN": "2560x1440"})
    STATE["env"].start()


def tearDownModule():
    STATE["env"].stop()
    STATE["tmp"].cleanup()


# ------------------------------------------------------------------------------------------------------------------------------ without Qt
class SourceRules(unittest.TestCase):
    def tree(self):
        return ast.parse(MODULE.read_bytes())

    def texts(self) -> list:
        tree = self.tree()
        docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body
                and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and " " in n.value and id(n) not in docs]

    def test_the_files_are_ascii_with_lf_line_ends_and_small(self):
        for path in (MODULE, ROOT / "tests" / "test_study_adddialog.py"):
            raw = path.read_bytes()
            self.assertNotIn(b"\r", raw, path.name)
            raw.decode("ascii")
            self.assertLess(len(raw), 200_000, path.name)
            self.assertLessEqual(max(len(line) for line in raw.split(b"\n")), 160, path.name)

    def test_importing_the_dialog_loads_no_reader_no_scan_and_not_the_study_window(self):
        top = []
        for node in self.tree().body:
            if isinstance(node, ast.ImportFrom):
                top += [node.module or ""] + [a.name for a in node.names]
            elif isinstance(node, ast.Import):
                top += [a.name for a in node.names]
        self.assertFalse({"study_window", "study_add", "study_scan", "study_readers", "study_checks", "study_fix", "window"} & set(top), top)

    def test_the_dialog_itself_writes_and_removes_nothing(self):
        writing = {"open", "remove", "unlink", "rmdir", "rename", "replace", "mkdir", "makedirs", "rmtree", "move", "copyfile", "copytree", "write_text",
                   "write_bytes", "QSettings"}
        called = set()
        for node in ast.walk(self.tree()):
            if isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name):
                    called.add(f.id)
                elif isinstance(f, ast.Attribute) and not (f.attr == "replace" and not (isinstance(f.value, ast.Name) and f.value.id == "os")):
                    called.add(f.attr)
        self.assertEqual(called & writing, set())

    def test_the_words_are_plain(self):
        texts = self.texts()
        self.assertGreater(len(texts), 40)
        self.assertEqual(contract.check_banned_words(texts), [])
        for text in (t for t in texts if "<p" not in t and "{{" not in t and "Q" not in t[:1]):
            for jargon in ("UTC", "offset", "JSON", "timestamp", "Traceback", "epoch", "SHA"):
                self.assertNotIn(jargon, text, text)

    def test_the_status_words_cover_every_status_of_study_add(self):
        tree = self.tree()
        values = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Tuple) and isinstance(node.value, ast.Tuple):
                for name, value in zip(node.targets[0].elts, node.value.elts):
                    if isinstance(value, ast.Constant):
                        values[name.id] = value.value
        self.assertEqual((values["_READY"], values["_NEEDS"], values["_THERE"], values["_BLOCKED"], values["_CANNOT"]), sa.STATUSES)


if HAVE_QT:
    from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, QPointF, QRect, Qt, QUrl
    from PySide6.QtGui import QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent, QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractButton, QApplication, QFileDialog, QLabel, QWidget

    from gazewake_qt import appearance, theme
    from gazewake_qt import study_adddialog as ad

    _TICK = threading.Event()                                        # never set: waiting for it lets the worker threads run (QTest.qWait would not)
    CHECKED, UNCHECKED = Qt.CheckState.Checked, Qt.CheckState.Unchecked

    def app() -> QApplication:
        appearance.prepare_offscreen()
        return appearance.make_app(["test"])

    def pump(milliseconds: int = 0) -> None:
        """Let events be handled and the worker threads go on."""
        until = time.monotonic() + milliseconds / 1000.0
        QCoreApplication.processEvents()
        while time.monotonic() < until:
            _TICK.wait(0.002)
            QCoreApplication.processEvents()

    def workers() -> list:
        return [t for t in threading.enumerate() if t.name == "gazewake-add" and t.is_alive()]

    class Spy:
        """The real function, which writes down what it was asked with. `hold(number of the call)` says which calls wait until they are released or asked to
        stop; `fail` is raised instead of the work."""

        def __init__(self, real, hold=None, fail=None):
            self.real, self.hold, self.fail = real, hold, fail
            self.calls: list = []

        def __call__(self, *args, progress=None, cancelled=None, **options):
            call = {"args": args, "options": options, "release": threading.Event(), "started": threading.Event(), "ended": threading.Event()}
            self.calls.append(call)
            try:
                if self.hold is not None and self.hold(len(self.calls)):
                    progress(0.25, "Working on a made-up file")
                    call["started"].set()
                    until = time.monotonic() + 60
                    while not call["release"].wait(0.005):
                        if cancelled() or time.monotonic() > until:
                            break
                call["started"].set()
                if self.fail is not None:
                    raise self.fail
                return self.real(*args, progress=progress, cancelled=cancelled, **options)
            finally:
                call["ended"].set()

    class HeldCopy:
        """The real copy, held in the middle of the first file whose name holds `at`: after a piece of it has been written into its temporary file."""

        def __init__(self, at: str):
            self.at = at
            self.inside, self.release = threading.Event(), threading.Event()

        def __call__(self, rows, progress=None, cancelled=None):
            seen = [0]

            def watched(fraction, sentence):
                progress(fraction, sentence)
                if sentence.startswith("Copying") and self.at in sentence:
                    seen[0] += 1
                    if seen[0] == 2:
                        self.inside.set()
                        until = time.monotonic() + 60
                        while not self.release.wait(0.005):
                            if cancelled() or time.monotonic() > until:
                                break
            return sa.copy(rows, progress=watched, cancelled=cancelled)

    class HeldLook:
        """The real recognise, held at its last step: the wristband tables of a zip lie unpacked in the temporary folder of the PC at that moment."""

        def __init__(self):
            self.inside, self.ended = threading.Event(), threading.Event()

        def __call__(self, paths, settings=None, progress=None, cancelled=None):
            def watched(fraction, sentence):
                progress(fraction, sentence)
                if sentence == "Putting the wristband tables together":
                    self.inside.set()
                    until = time.monotonic() + 60
                    while not cancelled() and time.monotonic() < until:
                        _TICK.wait(0.005)
            try:
                return sa.recognise(paths, settings, progress=watched, cancelled=cancelled)
            finally:
                self.ended.set()

    class QtCase(base.AddCase):
        """A made-up study and downloads of test_study_add.py, and dialogs that are closed again before the folders are removed."""

        @classmethod
        def setUpClass(cls):
            cls.qt = app()
            cls.themes = appearance.ThemeManager(cls.qt, "light")

        def setUp(self):
            super().setUp()
            self.themes.set_choice("light")
            for name in ("getOpenFileName", "getOpenFileNames", "getExistingDirectory", "getSaveFileName"):
                patch = mock.patch.object(QFileDialog, name, side_effect=AssertionError("a test opened a file dialog"))
                patch.start()
                self.addCleanup(patch.stop)

        def no_chooser(self, *_args):
            raise AssertionError("no file dialog was expected")

        def dialog(self, paths=(), info=None, folder=None, show=False, **options) -> "ad.AddDataDialog":
            options.setdefault("choose_files", self.no_chooser)
            options.setdefault("choose_folder", self.no_chooser)
            d = ad.AddDataDialog(str(self.root if folder is None else folder), info, None, [str(p) for p in paths], thememgr=self.themes, **options)
            d.seen = []
            d.adding.connect(lambda: d.seen.append(("adding", None)))
            d.added.connect(lambda report: d.seen.append(("added", report)))
            d.finished.connect(lambda _code: d.seen.append(("finished", None)))
            self.addCleanup(self.discard, d)
            if show:
                d.show()
                pump()
            return d

        def discard(self, d) -> None:
            self.assertTrue(d.shutdown(30), "a worker did not end")
            d.hide()
            d.deleteLater()
            pump()

        def wait(self, condition, what: str) -> None:
            until = time.monotonic() + 60
            while not condition():
                pump(4)
                if time.monotonic() > until:
                    self.fail(f"waited too long for {what}")
            pump()

        def settle(self, d) -> None:
            self.wait(lambda: not d.busy, "the dialog to finish")

        # ------------------------------------------------------------------------------------------------ made-up material
        def new_round(self) -> None:
            """A new study folder and downloads inside the test's temporary folder, for the next round of a test with several."""
            self.rounds = getattr(self, "rounds", 0) + 1
            self.root = self.tmp / f"round{self.rounds}" / "y" / "z" / "study"
            self.downloads = self.tmp / f"round{self.rounds}" / "downloads"
            self.root.mkdir(parents=True)
            self.downloads.mkdir()

        def study(self, **p02):
            """4 March 2031: P01 complete, P02 (walk 13:30) without an eye export and without wristband files."""
            values = {"eye": False, "wrist": "none", **p02}
            ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01", "10:00"), ss.Person("P02", "13:30", **values)])])
            return study_scan.scan_study(str(self.root))

        def mixed(self) -> list:
            """Downloads with every status: two ready items for P02, a weather table, one without a participant, one blocked, one that cannot be added."""
            self.eye("a_eye.zip", "13:30")
            self.gps("b_evening.gpx", "17:00", seed=5)
            self.write("c_air.csv", base.air_bytes(hours=("07:00", "17:00")))
            self.write("d_notes.txt", b"made-up notes\n")
            self.write("e_weather.csv", ss.weather_csv([ss.DAY1], station=11111))
            self.band("f_wrist", "band-P02", "13:30")
            return [self.downloads]

        def full(self, **options):
            info = self.study()
            d = self.dialog(self.mixed(), info=info, **options)
            self.settle(d)
            return d

        # ------------------------------------------------------------------------------------------------ the rows on the screen
        def at(self, d, kind: str, name: str = "") -> int:
            found = [n for n, r in enumerate(d._rows) if r.item.kind == kind and name in r.item.name]
            self.assertEqual(len(found), 1, f"{kind} {name}: {[(r.item.kind, r.item.name) for r in d._rows]}")
            return found[0]

        def cell(self, d, number: int, column: int) -> str:
            return d.table.item(number, column).text()

        def status(self, d, number: int) -> str:
            return self.cell(d, number, ad.COL_STATUS)

        def box(self, d, number: int, part: int = 0):
            return d._boxes[number][part]

        def words(self, box) -> list:
            return [box.itemText(i) for i in range(box.count())]

        def pick(self, d, number: int, value, part: int = 0) -> None:
            """What choosing an entry of the box does: the box shows it and says that the person activated it."""
            box = self.box(d, number, part)
            place = box.findData(value)
            self.assertGreaterEqual(place, 0, f"{value} is not offered: {self.words(box)}")
            box.setCurrentIndex(place)
            box.activated.emit(place)

        def tick(self, d, number: int, on: bool) -> None:
            d.table.item(number, ad.COL_ADD).setCheckState(CHECKED if on else UNCHECKED)

        def ticked(self, d, number: int):
            """True or False; None for a row without a box to tick."""
            state = d.table.item(number, ad.COL_ADD).data(Qt.ItemDataRole.CheckStateRole)
            return None if state is None else Qt.CheckState(state) == CHECKED

        def select(self, d, number: int) -> str:
            d.table.setCurrentCell(number, ad.COL_FILE)
            pump()
            return d.details.toPlainText()

    # -------------------------------------------------------------------------------------------------------------------------- before anything is added
    class Opening(QtCase):
        def test_an_empty_dialog_says_what_happens_and_what_to_do(self):
            d = self.dialog(info=self.study(), show=True)
            said = "The files are copied into the study folder. Your downloads are not changed, and nothing in the study is replaced."
            self.assertEqual(d.intro.text(), said)
            self.assertEqual((d.files_btn.text(), d.folder_btn.text(), d.close_btn.text()), ("Choose files...", "Choose folder...", "Close"))
            self.assertEqual((d.add_btn.text(), d.add_btn.isEnabled(), d.busy, d.changed_files, d.report), ("Add files", False, False, False, None))
            self.assertIs(d.stack.currentWidget(), d.empty)
            self.assertIn("drop the new downloads on this window", d.empty.text())
            self.assertEqual(d.message.text(), ad.START_LINE)
            self.assertFalse(d.progress_row.isVisible())
            self.assertIn(str(self.root), d.folder_label.text())
            self.assertTrue(d.files_btn.hasFocus())
            self.assertEqual(d.seen, [])

        def test_the_choosers_give_their_files_and_remember_where_they_were_used(self):
            first = self.eye("one/a_eye.zip", "13:30")
            second = self.gps("two/walk.gpx", "17:00")
            asked = []

            def files(parent, start):
                asked.append(("files", parent, start))
                return [str(first)] if len(asked) == 1 else []

            def folder(parent, start):
                asked.append(("folder", parent, start))
                return str(second.parent)
            d = self.dialog(info=self.study(), choose_files=files, choose_folder=folder)
            self.assertTrue(d.choose_files())
            self.settle(d)
            self.assertEqual((d.files_folder, d.table.rowCount()), (str(first.parent), 1))
            self.assertTrue(d.choose_folder())
            self.settle(d)
            self.assertEqual((d.folder_folder, d.table.rowCount()), (str(self.downloads), 2))
            self.assertFalse(d.choose_files(), "nothing was chosen")
            self.assertEqual([a[0] for a in asked], ["files", "folder", "files"])
            self.assertIs(asked[0][1], d)
            self.assertEqual(asked[2][2], str(first.parent), "the file chooser starts where it was used last")
            self.assertEqual(d.table.rowCount(), 2)

        def test_the_buttons_call_the_choosers(self):
            asked = []
            d = self.dialog(info=self.study(), choose_files=lambda *a: asked.append("files") or [], choose_folder=lambda *a: asked.append("folder") or "")
            d.files_btn.click()
            d.folder_btn.click()
            self.assertEqual((asked, d.busy), (["files", "folder"], False))

        def test_looking_runs_beside_the_screen_with_progress_and_nothing_is_added_meanwhile(self):
            recognise = Spy(sa.recognise, hold=lambda n: True)
            d = self.dialog(self.mixed(), info=self.study(), recognise=recognise, show=True)
            self.wait(lambda: recognise.calls and recognise.calls[0]["started"].is_set(), "the look")
            self.wait(lambda: d.progress.value() > 0, "the progress")
            self.assertTrue(d.busy and d.progress_row.isVisible() and d.cancel_btn.isEnabled())
            self.assertEqual((d.add_btn.isEnabled(), d.progress_label.text(), d.message.text()), (False, "Working on a made-up file", ad.LOOKING_LINE))
            self.assertIn("Looking at the files", d.empty.text())
            self.assertNotEqual(threading.current_thread().name, "gazewake-add")
            self.assertEqual(len(workers()), 1)
            recognise.calls[0]["release"].set()
            self.settle(d)
            self.assertFalse(d.progress_row.isVisible())
            self.assertIs(d.stack.currentWidget(), d.table)
            self.assertEqual((d.table.rowCount(), d.seen, workers()), (6, [], []))

        def test_nothing_found_is_said(self):
            nothing = self.tmp / "empty folder"
            nothing.mkdir()
            d = self.dialog([nothing], info=self.study())
            self.settle(d)
            self.assertEqual((d.table.rowCount(), d.message.text(), d.add_btn.isEnabled()), (0, ad.NOTHING_FOUND, False))
            self.assertIn(ad.NOTHING_FOUND, d.empty.text())

        def test_a_folder_that_cannot_receive_data_says_why(self):
            self.write("holiday.txt", b"x\n", base=self.root)
            self.eye()
            d = self.dialog([self.downloads])
            self.settle(d)
            self.assertTrue(d.message.text().startswith("[!] No study data was found"), d.message.text())
            self.assertEqual((d.table.rowCount(), d.add_btn.isEnabled(), d.empty.text()), (0, False, ad.REFUSED_TEXT))

        def test_every_failure_of_the_look_is_a_plain_sentence(self):
            for failure, words in ((StudyError("A made-up sentence."), "[!] A made-up sentence."), (MemoryError(), "not enough free memory"),
                                   (KeyError("secret"), "unexpected error stopped it (KeyError)")):
                d = self.dialog([self.downloads], info=None, recognise=Spy(sa.recognise, fail=failure))
                self.settle(d)
                self.assertIn(words, d.message.text())
                self.assertNotIn("secret", d.message.text())
                self.assertNotIn("Traceback", d.message.text())
                self.assertEqual((d.add_btn.isEnabled(), d.busy, d.seen), (False, False, []))

    class TheList(QtCase):
        def test_each_row_says_what_it_is_when_it_was_who_it_is_for_and_its_status(self):
            d = self.full()
            self.assertEqual([d.table.horizontalHeaderItem(i).text() for i in range(d.table.columnCount())], list(ad.COLUMNS))
            eye, evening, air = self.at(d, "eye"), self.at(d, "gps"), self.at(d, "air")
            notes, weather, wrist = self.at(d, "unknown"), self.at(d, "weather"), self.at(d, "wrist")
            row = [self.cell(d, eye, c) for c in (ad.COL_WHAT, ad.COL_FILE, ad.COL_WHEN, ad.COL_STATUS)]
            self.assertEqual(row, ["Eye-tracker export", "a_eye.zip", "4 Mar, 13:30-13:43", "Ready"])
            self.assertEqual([self.status(d, n) for n in (evening, air, notes, weather, wrist)],
                             ["Needs a participant", "Blocked", "Cannot be added", "Ready", "Ready"])
            self.assertEqual((self.box(d, eye).currentText(), self.box(d, eye, 1).currentText()), ("P02", "4 Mar 2031"))
            self.assertEqual(self.box(d, evening).currentText(), "choose...")
            self.assertEqual(self.words(self.box(d, evening)), ["choose...", "P01", "P02", "new: P03"])
            self.assertEqual(self.box(d, wrist).currentText(), "P02")
            self.assertEqual((self.box(d, air), self.cell(d, air, ad.COL_PERSON), self.box(d, air, 1).currentText()), (None, "all of that day", "4 Mar 2031"))
            self.assertEqual((d._boxes[weather], self.cell(d, weather, ad.COL_PERSON), self.cell(d, weather, ad.COL_DAY)), ((None, None), "whole study", "-"))
            self.assertEqual([self.cell(d, notes, c) for c in (ad.COL_WHEN, ad.COL_PERSON, ad.COL_DAY)], ["-", "-", "-"])
            for number in range(d.table.rowCount()):
                self.assertFalse(d.table.item(number, ad.COL_STATUS).icon().isNull(), "the mark: never colour alone")
            self.assertEqual([self.ticked(d, n) for n in (eye, evening, air, notes, weather, wrist)], [True, True, None, None, True, True])

        def test_the_destination_is_in_the_tooltip_and_in_the_details_of_the_selected_row(self):
            d = self.full()
            eye = self.at(d, "eye")
            for column in range(d.table.columnCount()):
                self.assertIn("Study_Data/310304/P02/eyetracker", d.table.item(eye, column).toolTip())
            text = self.select(d, eye)
            for words in ("Ready.", "Goes to: Study_Data/310304/P02/eyetracker (inside the study folder)", "Why: P02 is the only participant of this day",
                          "Recorded 13:30 to 13:43 on 4 Mar 2031", "File: a_eye.zip", f"From: {self.downloads}"):
                self.assertIn(words, text)
            text = self.select(d, self.at(d, "air"))
            self.assertIn("already has an air-sensor file: air_310304.csv", text)
            text = self.select(d, self.at(d, "wrist"))
            self.assertIn("Files: band-P02_2031-03-04_", text)
            text = self.select(d, self.at(d, "unknown"))
            self.assertEqual(text.count("has no place in a study"), 1, "the reason is said once")

        def test_the_first_row_that_needs_the_person_is_selected(self):
            d = self.full()
            self.assertEqual(d.table.currentRow(), self.at(d, "gps"))
            self.assertIn("Choose the participant it belongs to.", d.details.toPlainText())

        def test_a_file_name_with_special_signs_is_shown_as_it_is(self):
            self.gps("walk & <b>.gpx".replace("<", "(").replace(">", ")"), "13:30", seed=3)
            d = self.dialog([self.downloads], info=self.study(gps=False, eye=True))
            self.settle(d)
            self.assertIn("walk & (b).gpx", self.select(d, 0))
            self.assertIn("walk &amp; (b).gpx", d.table.item(0, 2).toolTip())

        def test_a_row_without_a_participant_stops_adding_until_one_is_chosen_or_the_tick_is_taken_away(self):
            d = self.full()
            evening = self.at(d, "gps")
            self.assertEqual((d.add_btn.text(), d.add_btn.isEnabled(), d.files_to_add()), ("Add 5 files", False, 5))
            self.assertEqual(d.message.text(), "Choose a participant for 1 row that needs one, or take its tick away.")
            self.tick(d, evening, False)
            self.assertEqual(self.status(d, evening), "Left out")
            self.settle(d)
            self.assertEqual((d.add_btn.text(), d.add_btn.isEnabled()), ("Add 5 files", True))
            self.assertEqual(d.message.text(), "Nothing is copied until you press \"Add 5 files\". 2 rows cannot be added: select one to see why.")
            self.tick(d, evening, True)
            self.settle(d)
            self.assertEqual((self.status(d, evening), d.add_btn.isEnabled()), ("Needs a participant", False))
            self.pick(d, evening, "P03")
            self.settle(d)
            self.assertEqual((self.status(d, evening), self.box(d, evening).currentText()), ("Ready", "new: P03"))
            self.assertEqual((d.add_btn.text(), d.add_btn.isEnabled()), ("Add 6 files", True))

        def test_the_button_counts_the_files_of_the_ticked_rows(self):
            d = self.full()
            evening, wrist = self.at(d, "gps"), self.at(d, "wrist")
            self.tick(d, evening, False)
            self.tick(d, wrist, False)
            self.settle(d)
            self.assertEqual(d.add_btn.text(), "Add 2 files")
            self.tick(d, self.at(d, "eye"), False)
            self.settle(d)
            self.assertEqual((d.add_btn.text(), d.add_btn.isEnabled()), ("Add 1 file", True))
            self.tick(d, self.at(d, "weather"), False)
            self.settle(d)
            self.assertEqual((d.add_btn.text(), d.add_btn.isEnabled()), ("Add files", False))
            self.assertTrue(d.message.text().startswith("There is nothing to add."), d.message.text())
            self.assertEqual([ad.add_text(n) for n in (0, 1, 2)], ["Add files", "Add 1 file", "Add 2 files"])

        def test_only_what_the_person_picked_is_given_as_a_choice(self):
            plan = Spy(sa.plan)
            d = self.full(plan=plan)
            eye, evening = self.at(d, "eye"), self.at(d, "gps")
            self.assertEqual((len(plan.calls), plan.calls[0]["args"][2], plan.calls[0]["options"]["leave_out"]), (1, {}, set()))
            self.pick(d, evening, "P03")
            self.settle(d)
            self.assertEqual(plan.calls[-1]["args"][2], {evening: ("P03", D1)})
            self.assertIn("Chosen by you.", self.select(d, evening))
            self.pick(d, eye, "P02")                                  # what the box shows already: not a choice of the person
            self.assertFalse(d.busy)
            self.assertEqual((len(plan.calls), d._choices), (2, {evening: ("P03", D1)}))
            self.pick(d, evening, "P01")
            self.settle(d)
            self.assertEqual(plan.calls[-1]["args"][2], {evening: ("P01", D1)})
            self.assertEqual(self.status(d, evening), "Blocked")
            self.assertIn("P01 already has a GPS file", self.select(d, evening))
            self.pick(d, evening, None)
            self.settle(d)
            self.assertEqual((self.status(d, evening), plan.calls[-1]["args"][2]), ("Needs a participant", {evening: (None, D1)}))

        def test_a_new_day_keeps_only_a_participant_that_the_person_picked(self):
            ss.build_study(self.root, [ss.Day(ss.DAY1, [ss.Person("P01", "10:00"), ss.Person("P02", "13:30", eye=False)]),
                                       ss.Day(ss.DAY2, [ss.Person("P03", "09:00")])])
            self.eye("a_eye.zip", "13:30")
            plan = Spy(sa.plan)
            d = self.dialog([self.downloads], info=study_scan.scan_study(str(self.root)), plan=plan)
            self.settle(d)
            self.assertEqual((self.box(d, 0).currentData(), self.words(self.box(d, 0, 1))), ("P02", ["4 Mar 2031", "5 Mar 2031"]))
            self.pick(d, 0, "2031-03-05", part=1)
            self.settle(d)
            self.assertEqual(plan.calls[-1]["args"][2], {0: (None, "2031-03-05")}, "the suggested participant of the other day is not carried over")
            self.assertEqual((self.status(d, 0), self.box(d, 0).currentText()), ("Needs a participant", "choose..."))
            self.pick(d, 0, "P03")
            self.settle(d)
            self.pick(d, 0, D1, part=1)
            self.settle(d)
            self.assertEqual(plan.calls[-1]["args"][2], {0: ("P03", D1)}, "what the person picked stays")
            self.assertEqual((self.status(d, 0), self.box(d, 0).currentData()), ("Blocked", "P03"))
            self.assertIn("P03 is already used on 5 Mar 2031", self.select(d, 0))

        def test_the_mouse_wheel_scrolls_and_never_changes_a_box(self):
            plan = Spy(sa.plan)
            info = self.study()
            d = self.dialog(self.mixed(), info=info, plan=plan, show=True)
            self.settle(d)
            box = self.box(d, self.at(d, "eye"))
            box.setFocus()
            before, calls = box.currentIndex(), len(plan.calls)
            for turn in (-120, 120, -240):
                ev = QWheelEvent(QPointF(5, 5), QPointF(box.mapToGlobal(QPoint(5, 5))), QPoint(0, 0), QPoint(0, turn), Qt.MouseButton.NoButton,
                                 Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
                QApplication.sendEvent(box, ev)
                pump()
            self.assertEqual((box.currentIndex(), d._choices, len(plan.calls), d.busy), (before, {}, calls, False))

        def test_the_keyboard_picks_ticks_and_never_adds_by_enter(self):
            d = self.full(show=True)
            evening = self.at(d, "gps")
            box = self.box(d, evening)
            box.setFocus()
            pump()
            self.assertEqual(d.table.currentRow(), evening)
            QTest.keyClick(box, Qt.Key.Key_Down)
            self.settle(d)
            self.assertEqual(d._choices, {evening: ("P01", D1)})
            eye = self.at(d, "eye")
            d.table.setFocus()
            d.table.setCurrentCell(eye, ad.COL_STATUS)
            QTest.keyClick(d.table, Qt.Key.Key_Space)
            self.settle(d)
            self.assertEqual((self.ticked(d, eye), self.status(d, eye)), (False, "Left out"))
            QTest.keyClick(d.table, Qt.Key.Key_Space)
            self.settle(d)
            self.assertTrue(self.ticked(d, eye))
            self.tick(d, evening, False)
            self.settle(d)
            self.assertTrue(d.add_btn.isEnabled())
            for widget in (d, d.table, box, d.details):
                widget.setFocus()
                QTest.keyClick(widget, Qt.Key.Key_Return)
                QTest.keyClick(widget, Qt.Key.Key_Enter)
                pump()
            self.assertEqual((d.seen, d.busy, d.isVisible()), ([], False, True))

        def test_tab_reaches_the_boxes_of_the_table(self):
            d = self.full(show=True)
            d.table.setFocus()
            reached = []
            for _ in range(20):
                QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
                pump()
                reached.append(QApplication.focusWidget())
                if reached[-1] is d.details:
                    break
            expected = [box for pair in d._boxes for box in pair if box is not None]
            self.assertEqual(reached, [*expected, d.details])

        def test_a_click_on_the_box_of_a_row_takes_its_tick_away(self):
            d = self.full(show=True)
            eye = self.at(d, "eye")
            d.table.scrollToItem(d.table.item(eye, ad.COL_ADD))
            where = d.table.visualItemRect(d.table.item(eye, ad.COL_ADD))
            QTest.mouseClick(d.table.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(where.left() + 11, where.center().y()))
            self.settle(d)
            self.assertEqual((self.ticked(d, eye), self.status(d, eye), d.table.currentRow()), (False, "Left out", eye))

        def test_an_unticked_row_takes_no_place_from_the_others(self):
            info = self.study(gps=False, eye=True)
            self.gps("a.gpx", "13:30", seed=3)
            self.gps("b.gpx", "13:30", seed=4)
            plan = Spy(sa.plan)
            d = self.dialog([self.downloads], info=info, plan=plan)
            self.settle(d)
            self.assertEqual([self.status(d, n) for n in (0, 1)], ["Needs a participant"] * 2)
            self.pick(d, 0, "P02")
            self.pick(d, 1, "P02")
            self.settle(d)
            self.assertEqual([self.status(d, n) for n in (0, 1)], ["Blocked"] * 2)
            self.assertEqual([self.ticked(d, n) for n in (0, 1)], [True, True], "one of them can be left out")
            self.assertIn("Another item of this list wants the same place: b.gpx", self.select(d, 0))
            self.tick(d, 1, False)
            self.settle(d)
            self.assertEqual(plan.calls[-1]["options"]["leave_out"], {1})
            self.assertEqual([self.status(d, n) for n in (0, 1)], ["Ready", "Left out"])
            self.assertEqual((d.add_btn.text(), d.add_btn.isEnabled()), ("Add 1 file", True))

        def test_a_row_that_the_study_blocks_has_no_tick(self):
            d = self.full()
            air = self.at(d, "air")
            self.assertIsNone(self.ticked(d, air))
            self.assertFalse(d.table.item(air, ad.COL_ADD).flags() & Qt.ItemFlag.ItemIsUserCheckable)

        def test_places_worked_out_for_earlier_choices_are_thrown_away(self):
            plan = Spy(sa.plan, hold=lambda n: n in (2, 3))
            d = self.full(plan=plan)
            evening = self.at(d, "gps")
            self.tick(d, evening, False)
            self.wait(lambda: len(plan.calls) == 2 and plan.calls[1]["started"].is_set(), "the first plan")
            self.assertEqual((d.add_btn.isEnabled(), d.busy), (False, True))
            self.assertIn(ad.CHECKING_LINE, d.message.text())
            self.assertTrue(self.box(d, evening).isEnabled(), "choices can still be made")
            self.pick(d, evening, "P03")
            self.assertTrue(plan.calls[1]["ended"].wait(30), "the earlier plan is asked to stop")
            self.wait(lambda: len(plan.calls) == 3 and plan.calls[2]["started"].is_set(), "the second plan")
            pump(30)
            self.assertEqual((self.box(d, evening).currentData(), self.status(d, evening), d.add_btn.isEnabled()), ("P03", "Left out", False))
            plan.calls[2]["release"].set()
            self.settle(d)
            self.assertEqual(plan.calls[2]["args"][2], {evening: ("P03", D1)})
            self.assertEqual(plan.calls[2]["options"]["leave_out"], {evening})
            self.assertTrue(d.add_btn.isEnabled())

        def test_a_check_that_fails_says_why_and_nothing_can_be_added(self):
            def failing(*args, **options):
                if args[2]:
                    raise StudyError("The made-up drive is gone.")
                return sa.plan(*args, **options)
            d = self.full(plan=failing)
            evening = self.at(d, "gps")
            self.pick(d, evening, "P03")
            self.settle(d)
            self.assertEqual((d.message.text(), d.add_btn.isEnabled()), ("[!] The made-up drive is gone.", False))
            self.assertFalse(d.add())

    class MoreFiles(QtCase):
        def test_more_files_are_looked_at_together_and_choices_and_ticks_stay(self):
            tables = self.band("band", "band-P02", "13:30")
            evening = self.gps("later/evening.gpx", "17:00", seed=5)
            other = self.gps("later/night.gpx", "19:00", seed=6)
            recognise = Spy(sa.recognise)
            d = self.dialog([tables[0], evening, other], info=self.study(), recognise=recognise)
            self.settle(d)
            self.pick(d, self.at(d, "gps", "evening"), "P03")
            self.tick(d, self.at(d, "gps", "night"), False)
            self.settle(d)
            self.assertTrue(d.add_paths([str(tables[1]), str(tables[2])]))
            self.settle(d)
            self.assertEqual(recognise.calls[-1]["args"][0], [str(p) for p in (tables[0], evening, other, tables[1], tables[2])])
            self.assertEqual(d.table.rowCount(), 3)
            self.assertIn("3 tables", self.cell(d, self.at(d, "wrist"), ad.COL_FILE))
            evening_row, night = self.at(d, "gps", "evening"), self.at(d, "gps", "night")
            self.assertEqual((d._choices, d._left_out), ({evening_row: ("P03", D1)}, {night}))
            self.assertEqual((self.box(d, evening_row).currentData(), self.ticked(d, night)), ("P03", False))

        def test_choices_and_ticks_follow_their_files(self):
            def item(kind, *files):
                return sa.Item(kind, list(files))
            a, b, c, z = (str(self.downloads / n) for n in ("a.csv", "b.csv", "c.csv", "z.zip"))
            old = [item("wrist", a), item("wrist", b), item("gps", c), item("wrist", (z, "m.csv"))]
            new = [item("gps", c), item("wrist", a, b), item("wrist", (z, "m.csv")), item("wrist", (z, "other.csv"))]
            choices = {0: ("P01", D1), 1: ("P02", D1), 2: ("P03", D1), 3: (None, D1)}
            got = ad.carry_over(old, new, choices, {1}, {0, 2})
            self.assertEqual(got[0], {0: ("P03", D1), 2: (None, D1)}, "two different choices for one new row: none is taken")
            self.assertEqual(got[1], {1})
            self.assertEqual(got[2], {0}, "a row counts as added only when all its files were")
            same = ad.carry_over(old, new, {0: ("P01", D1), 1: ("P01", D1)}, set(), {0, 1})
            self.assertEqual((same[0], same[2]), ({1: ("P01", D1)}, {1}))

        def test_files_chosen_while_looking_join_the_look(self):
            first, second = self.eye("a_eye.zip", "13:30"), self.gps("evening.gpx", "17:00")
            recognise = Spy(sa.recognise, hold=lambda n: n == 1)
            d = self.dialog([first], info=self.study(), recognise=recognise)
            self.wait(lambda: recognise.calls and recognise.calls[0]["started"].is_set(), "the look")
            self.assertTrue(d.add_paths(str(second)))
            self.settle(d)
            self.assertTrue(recognise.calls[0]["ended"].is_set())
            self.assertEqual((recognise.calls[1]["args"][0], d.table.rowCount()), ([str(first), str(second)], 2))
            self.assertFalse(d.add_paths([]))
            self.assertFalse(d.add_paths(["  "]))

        def test_cancel_while_looking_keeps_what_was_shown(self):
            first, second = self.eye("a_eye.zip", "13:30"), self.gps("evening.gpx", "17:00")
            recognise = Spy(sa.recognise, hold=lambda n: n in (2, 3))
            d = self.dialog([first], info=self.study(), recognise=recognise, show=True)
            self.settle(d)
            d.add_paths([str(second)])
            self.wait(lambda: len(recognise.calls) == 2 and recognise.calls[1]["started"].is_set(), "the second look")
            self.assertFalse(self.box(d, 0).isEnabled(), "nothing is changed while files are looked at")
            self.assertFalse(d.table.item(0, ad.COL_ADD).flags() & Qt.ItemFlag.ItemIsUserCheckable)
            d.cancel_btn.click()
            self.assertEqual((d.busy, d.message.text(), d.table.rowCount()), (False, ad.LOOK_STOPPED, 1))
            self.assertTrue(recognise.calls[1]["ended"].wait(30))
            pump(30)
            self.assertEqual((d.table.rowCount(), d.add_btn.isEnabled(), self.box(d, 0).isEnabled()), (1, True, True))
            self.assertFalse(d.cancel())
            d.add_paths([str(second)])                                # the files given up are asked for again, with those shown
            self.wait(lambda: len(recognise.calls) == 3 and recognise.calls[2]["started"].is_set(), "the third look")
            QTest.keyClick(d, Qt.Key.Key_Escape)
            self.assertEqual((d.busy, d.isVisible(), d.table.rowCount()), (False, True, 1), "Escape stops the work first")
            QTest.keyClick(d, Qt.Key.Key_Escape)
            self.assertFalse(d.isVisible())

        def test_cancel_of_the_first_look_leaves_an_empty_dialog(self):
            recognise = Spy(sa.recognise, hold=lambda n: n == 1)
            d = self.dialog([self.eye()], info=self.study(), recognise=recognise)
            self.wait(lambda: recognise.calls and recognise.calls[0]["started"].is_set(), "the look")
            self.assertTrue(d.cancel())
            self.assertEqual((d.busy, d.table.rowCount(), d.message.text()), (False, 0, ad.LOOK_STOPPED))

    # -------------------------------------------------------------------------------------------------------------------------- adding
    class Adding(QtCase):
        def ready(self, **options):
            d = self.full(**options)
            self.tick(d, self.at(d, "gps"), False)
            self.settle(d)
            return d

        def test_the_ticked_ready_rows_are_added_and_the_window_is_told(self):
            copy = Spy(sa.copy)
            d = self.ready(copy=copy, show=True)
            weather = self.at(d, "weather")
            self.tick(d, weather, False)
            self.settle(d)
            before = ss.snapshot(self.tmp)
            d.add_btn.setFocus()
            d.add_btn.click()
            self.assertEqual([name for name, _ in d.seen], ["adding"])
            self.settle(d)
            self.assertEqual([r.item.kind for r in copy.calls[0]["args"][0]], ["eye", "wrist"])
            self.assertEqual([name for name, _ in d.seen], ["adding", "added"])
            report = d.seen[1][1]
            self.assertIs(report, d.report)
            self.assertEqual((report.files_added, report.participants, report.not_added, d.changed_files), (4, [("P02", D1)], [], True))
            self.assert_only_added(before, report)
            eye, wrist = self.at(d, "eye"), self.at(d, "wrist")
            self.assertEqual([self.status(d, n) for n in (eye, wrist, weather)], ["Added", "Added", "Left out"])
            self.assertEqual([self.ticked(d, n) for n in (eye, wrist, weather)], [None, None, False])
            self.assertFalse(self.box(d, eye).isEnabled() or self.box(d, wrist, 1).isEnabled())
            summary = d.details.toPlainText()
            self.assertIn("4 files were added to the study.", summary)
            self.assertIn("Added: a_eye.zip, in Study_Data/310304/P02/eyetracker", summary)
            self.assertIn("in Study_Data/310304/P02/empatica", summary)
            self.assertEqual((d.message.text(), d.add_btn.text(), d.add_btn.isEnabled()), ("4 files were added to the study.", "Add files", False))
            self.assertTrue(d.close_btn.hasFocus() and d.isVisible())
            self.assertIn("It was added to the study just now.", self.select(d, eye))
            p02 = next(p for p in study_scan.scan_study(str(self.root)).participants if p.pid == "P02")
            self.assertEqual([f.code for f in p02.findings if f.severity == "problem"], [])
            self.assertEqual({p02.sources[s].status for s in ("eye", "gps", "wrist")}, {"ok"})

        def test_the_rest_can_be_added_afterwards(self):
            d = self.ready()
            d.add()
            self.settle(d)
            evening = self.at(d, "gps")
            self.assertEqual(self.words(self.box(d, evening)), ["choose...", "P01", "P02", "new: P03"])
            self.tick(d, evening, True)
            self.pick(d, evening, "P03")
            self.settle(d)
            self.assertEqual((d.add_btn.text(), d.add_btn.isEnabled()), ("Add 1 file", True))
            self.assertNotIn("were added", d.message.text())
            d.add()
            self.settle(d)
            self.assertEqual([name for name, _ in d.seen], ["adding", "added", "adding", "added"])
            self.assertEqual(d.report.participants, [("P03", D1)])
            self.assertEqual([self.status(d, n) for n in (evening, self.at(d, "eye"))], ["Added", "Added"])
            d.add_paths([str(self.downloads)])                        # looked at once more: they stay marked as added
            self.settle(d)
            self.assertEqual([self.status(d, n) for n in (self.at(d, "gps"), self.at(d, "eye"), self.at(d, "wrist"))], ["Added"] * 3)
            self.assertFalse(d.add_btn.isEnabled())

        def test_a_new_study_is_started_from_downloads_and_reads_without_findings(self):
            start = base.at("10:00")
            points = base.points_of(start)
            self.eye("export.zip", "10:00")
            self.write("walk.gpx", base.gpx_bytes(points))
            self.band("wristband", "band-P01", "10:00")
            self.write("air.csv", base.air_bytes(walks=(points,)))
            self.write("weather.csv", base.weather_bytes(ss.DAY1))
            d = self.dialog([self.downloads])
            self.settle(d)
            self.assertEqual(sorted(self.status(d, n) for n in range(d.table.rowCount())), ["Ready"] * 5)
            self.assertEqual({self.box(d, self.at(d, k)).currentText() for k in ("eye", "gps", "wrist")}, {"new: P01"})
            before = ss.snapshot(self.tmp)
            self.assertTrue(d.add())
            self.settle(d)
            self.assert_only_added(before, d.report)
            self.assertEqual((d.report.files_added, d.report.participants), (7, [("P01", D1)]))
            info = study_scan.scan_study(str(self.root))
            self.assertEqual([(p.pid, p.day) for p in info.participants], [("P01", D1)])
            self.assertEqual([f.text for f in info.participants[0].findings if f.severity != "note"], [])
            self.assertEqual([self.status(d, n) for n in range(5)], ["Added"] * 5)

        def test_while_files_are_copied_nothing_can_be_changed_and_progress_is_shown(self):
            held = HeldCopy("a_eye.zip")
            d = self.ready(copy=held, show=True)
            self.assertTrue(d.add())
            self.wait(held.inside.is_set, "the copy")
            self.wait(lambda: "a_eye.zip" in d.progress_label.text(), "the progress")
            self.assertRegex(d.progress_label.text(), r"^\d+ % of \d+ [KMG]B   Copying a_eye\.zip$")
            self.assertTrue(d.busy and d.progress_row.isVisible() and d.cancel_btn.isEnabled() and d.cancel_btn.hasFocus())
            self.assertEqual((d.add_btn.isEnabled(), d.files_btn.isEnabled(), d.folder_btn.isEnabled()), (False, False, False))
            self.assertEqual((d.close_btn.text(), d.message.text()), ("Stop and close", ad.COPYING_LINE))
            self.assertFalse(any(box.isEnabled() for pair in d._boxes for box in pair if box is not None))
            self.assertFalse(any(d.table.item(n, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable for n in range(d.table.rowCount())))
            self.assertFalse(d.add_paths([str(self.downloads)]))
            self.assertFalse(d.choose_files() or d.choose_folder() or d.add())
            held.release.set()
            self.settle(d)
            self.assertEqual((d.close_btn.text(), d.files_btn.isEnabled(), self.parts_left()), ("Close", True, []))

        def test_cancel_in_the_middle_tells_what_was_added_and_leaves_no_temporary_file(self):
            held = HeldCopy("e_weather.csv")
            d = self.ready(copy=held, show=True)
            before = ss.snapshot(self.tmp)
            d.add()
            self.wait(held.inside.is_set, "the second file")
            self.assertEqual(len(self.parts_left()), 1, "the copy is in the middle of a file")
            d.cancel_btn.click()
            self.assertEqual((d.progress_label.text(), d.cancel_btn.isEnabled()), (ad.STOPPING, False))
            self.settle(d)
            self.assertEqual(self.parts_left(), [])
            self.assertEqual([name for name, _ in d.seen], ["adding", "added"])
            report = d.seen[1][1]
            self.assertEqual((report.cancelled, [a.kind for a in report.added], [n.name for n in report.not_added][0]), (True, ["eye"], "e_weather.csv"))
            self.assert_only_added(before, report)
            self.assertTrue(d.isVisible() and d.changed_files)
            self.assertTrue(d.message.text().startswith("Stopped. 1 file was added to the study."), d.message.text())
            self.assertIn("Not added: e_weather.csv. Stopped before it was added.", d.details.toPlainText())
            self.assertEqual([self.status(d, self.at(d, k)) for k in ("eye", "weather", "wrist")], ["Added", "Ready", "Ready"])
            self.assertEqual(d.add_btn.text(), "Add 4 files")

        def test_escape_while_copying_stops_the_copy_and_keeps_the_window(self):
            held = HeldCopy("a_eye.zip")
            d = self.ready(copy=held, show=True)
            d.add()
            self.wait(held.inside.is_set, "the copy")
            QTest.keyClick(d.cancel_btn, Qt.Key.Key_Escape)
            self.settle(d)
            self.assertEqual((d.isVisible(), self.parts_left(), [name for name, _ in d.seen]), (True, [], ["adding"]))
            self.assertEqual((d.changed_files, d.report.files_added, d.report.cancelled), (False, 0, True))
            self.assertTrue(d.message.text().startswith("Stopped. Nothing was added to the study."), d.message.text())

        def test_closing_while_copying_stops_waits_tells_and_leaves_no_temporary_file(self):
            for way in ("the button", "the window's own close", "never shown"):
                with self.subTest(way):
                    self.new_round()
                    held = HeldCopy("e_weather.csv")
                    d = self.ready(copy=held, show=way != "never shown")
                    before = ss.snapshot(self.tmp)
                    d.add()
                    self.wait(held.inside.is_set, "the copy")
                    self.assertEqual(len(self.parts_left()), 1)
                    if way == "the button":
                        d.close_btn.click()
                    else:
                        d.close()
                    self.assertEqual((self.parts_left(), workers(), d.busy), ([], [], False), "closing returns only when the copy has ended")
                    names = [name for name, _ in d.seen]
                    self.assertEqual(names[:2], ["adding", "added"])
                    if way != "never shown":
                        self.assertEqual(names, ["adding", "added", "finished"], "the window hears of the new files before the dialog is finished")
                    report = d.seen[1][1]
                    self.assertEqual((report.cancelled, report.files_added, d.changed_files), (True, 1, True))
                    self.assert_only_added(before, report)
                    pump(50)
                    self.assertEqual([name for name, _ in d.seen], names, "told once")
                    self.assertFalse(d.add_paths([str(self.downloads)]))
                    self.assertFalse(d.add())
                    self.discard(d)

        def test_a_listener_that_closes_the_dialog_before_the_copy_stops_it(self):
            copy = Spy(sa.copy)
            d = self.ready(copy=copy, show=True)
            d.adding.connect(d.reject)
            self.assertFalse(d.add())
            pump(20)
            self.assertEqual((copy.calls, d.isVisible()), ([], False))

        def test_a_copy_that_breaks_off_still_tells_the_window(self):
            for failure, words in ((MemoryError(), "not enough free memory"), (OSError("secret"), "unexpected error stopped it (OSError)")):
                with self.subTest(type(failure).__name__):
                    self.new_round()
                    d = self.ready(copy=Spy(sa.copy, fail=failure))
                    d.add()
                    self.settle(d)
                    self.assertEqual([(name, value) for name, value in d.seen], [("adding", None), ("added", None)])
                    self.assertEqual((d.changed_files, d.report), (True, None))
                    self.assertIn(ad.BROKE_OFF, d.message.text())
                    self.assertIn(words, d.message.text())
                    self.assertNotIn("secret", d.message.text())

        def test_a_copy_that_adds_nothing_says_why_and_does_not_say_added(self):
            d = self.ready()
            for name in ("a_eye.zip", "e_weather.csv"):
                os.remove(self.downloads / name)                      # the test's own downloads, gone between the list and the button
            for path in (self.downloads / "f_wrist").iterdir():
                os.remove(path)
            d.add()
            self.settle(d)
            self.assertEqual(([name for name, _ in d.seen], d.changed_files, d.report.files_added), (["adding"], False, 0))
            self.assertTrue(d.message.text().startswith("Nothing was added to the study. 3 items were not added."), d.message.text())
            self.assertIn("Not added: a_eye.zip. The file a_eye.zip is no longer there", d.details.toPlainText())
            self.assertEqual([self.status(d, self.at(d, k)) for k in ("eye", "weather", "wrist")], ["Blocked"] * 3)

        def test_the_summary_gives_way_to_a_row_that_is_chosen(self):
            d = self.ready(show=True)
            d.add()
            self.settle(d)
            self.assertIn("were added to the study", d.details.toPlainText())
            self.assertEqual(d.table.currentRow(), -1)
            evening = self.at(d, "gps")
            self.assertIn("File: b_evening.gpx", self.select(d, evening))

    # -------------------------------------------------------------------------------------------------------------------------- dropping and closing
    class Dropping(QtCase):
        def mime(self, *urls) -> QMimeData:
            data = QMimeData()
            data.setUrls([QUrl.fromLocalFile(str(u)) if not str(u).startswith("http") else QUrl(str(u)) for u in urls])
            self.keep = data                                          # the events hold a pointer to it only
            return data

        def drop(self, d, data, actions=None):
            actions = Qt.DropAction.CopyAction | Qt.DropAction.MoveAction if actions is None else actions
            with warnings.catch_warnings():                           # PySide marks these constructors as old; there are no newer ones for a test
                warnings.simplefilter("ignore", DeprecationWarning)
                enter = QDragEnterEvent(QPoint(20, 200), actions, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                move = QDragMoveEvent(QPoint(22, 202), actions, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            dropped = QDropEvent(QPointF(22, 202), actions, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            for ev in (enter, move, dropped):
                ev.setDropAction(Qt.DropAction.MoveAction)            # as when the person holds Shift: the files' program would delete them
                ev.ignore()
                QApplication.sendEvent(d, ev)
            return enter, move, dropped

        def test_dropped_texts_are_paths_of_files_and_addresses(self):
            data = QMimeData()
            data.setUrls([QUrl.fromLocalFile(str(self.downloads / "a b.gpx")), QUrl("https://example.invalid/x.gpx"), QUrl("file://server/share/x.gpx")])
            got = ad.dropped_paths(data)
            self.assertEqual(os.path.normpath(got[0]), str(self.downloads / "a b.gpx"))
            self.assertEqual(got[1], "https://example.invalid/x.gpx")
            self.assertEqual(got[2].replace("\\", "/"), "//server/share/x.gpx")

        def test_the_study_window_can_take_drops_by_the_same_rule(self):
            data = self.mime(self.eye("a_eye.zip", "13:30"))
            move, both = Qt.DropAction.MoveAction, Qt.DropAction.CopyAction | Qt.DropAction.MoveAction
            for actions, mime, taken in ((both, data, True), (move, data, False), (Qt.DropAction.LinkAction, data, False), (both, QMimeData(), False)):
                ev = QDropEvent(QPointF(5, 5), actions, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                ev.setDropAction(move)
                self.assertEqual((ad.accept_as_copy(ev), ev.isAccepted()), (taken, taken), (actions, mime.hasUrls()))
                if taken:
                    self.assertEqual(ev.dropAction(), Qt.DropAction.CopyAction)

        def test_files_and_folders_are_taken_as_a_copy_only(self):
            first = self.eye("one/a_eye.zip", "13:30")
            self.gps("two/walk.gpx", "17:00")
            d = self.dialog(info=self.study(), show=True)
            self.assertTrue(d.acceptDrops())
            events = self.drop(d, self.mime(first, self.downloads / "two"))
            for ev in events:
                self.assertTrue(ev.isAccepted())
                self.assertEqual(ev.dropAction(), Qt.DropAction.CopyAction, "never a move")
            self.settle(d)
            self.assertEqual(d.table.rowCount(), 2)
            self.assertTrue(first.exists())

        def test_what_cannot_be_copied_is_not_taken(self):
            first = self.eye("a_eye.zip", "13:30")
            d = self.dialog(info=self.study(), show=True)
            for ev in self.drop(d, self.mime(first), Qt.DropAction.MoveAction):
                self.assertFalse(ev.isAccepted())
            text = QMimeData()
            text.setText("just words")
            for ev in self.drop(d, text):
                self.assertFalse(ev.isAccepted())
            self.assertEqual((d.busy, d.table.rowCount()), (False, 0))

        def test_web_addresses_and_network_paths_are_listed_with_the_reason(self):
            d = self.dialog(info=self.study(), show=True)
            data = QMimeData()
            data.setUrls([QUrl("https://example.invalid/walk.gpx"), QUrl("file://no-such-server.invalid/share/walk.gpx")])
            self.keep = data
            self.drop(d, data)
            self.settle(d)
            self.assertEqual([self.status(d, n) for n in range(d.table.rowCount())], ["Cannot be added"] * 2)
            self.assertIn("web address", self.select(d, 0))
            self.assertIn("This is on a network", self.select(d, 1))
            self.assertFalse(d.add_btn.isEnabled())

        def test_nothing_is_taken_while_files_are_copied(self):
            held = HeldCopy("a_eye.zip")
            first = self.eye("a_eye.zip", "13:30")
            d = self.dialog([first], info=self.study(), copy=held, show=True)
            self.settle(d)
            d.add()
            self.wait(held.inside.is_set, "the copy")
            for ev in self.drop(d, self.mime(first)):
                self.assertFalse(ev.isAccepted())
            held.release.set()
            self.settle(d)

        def test_a_drop_on_any_part_of_the_dialog_reaches_the_dialog(self):
            d = self.full(show=True)
            d.resize(890, 600)
            pump()
            for x in range(10, 890, 55):
                for y in range(10, 600, 23):
                    widget = d.childAt(x, y) or d
                    while widget is not d and not widget.acceptDrops():
                        widget = widget.parentWidget()
                    self.assertIs(widget, d, (x, y))

    class Closing(QtCase):
        def test_closing_while_looking_stops_waits_and_reports_nothing(self):
            for way in ("reject", "close"):
                with self.subTest(way):
                    recognise = Spy(sa.recognise, hold=lambda n: True)
                    self.eye("a_eye.zip", "13:30")
                    d = self.dialog([self.downloads], recognise=recognise, show=way == "reject")
                    self.wait(lambda: recognise.calls and recognise.calls[0]["started"].is_set(), "the look")
                    before = ss.snapshot(self.tmp)
                    getattr(d, way)()
                    self.assertTrue(recognise.calls[0]["ended"].is_set())
                    self.assertEqual((workers(), d.busy), ([], False))
                    pump(40)
                    self.assertEqual((d.table.rowCount(), [name for name, _ in d.seen if name != "finished"], d.changed_files), (0, [], False))
                    self.assertEqual((ss.snapshot(self.tmp), self.parts_left()), (before, []))
                    self.assertFalse(d.add_paths([str(self.downloads)]))
                    self.assertTrue(d.shutdown())

        def test_stopping_while_wristband_tables_are_unpacked_leaves_no_temporary_file(self):
            info = self.study()
            tables = base.wrist_tables("band-P02", base.at("13:30"))
            self.write("wristband.zip", base.zip_bytes({f"export/{name}": data for name, data in tables.items()}))
            for way in ("the Close button", "the window's own close", "Cancel"):
                with self.subTest(way):
                    scratch = self.system_temp()
                    held = HeldLook()
                    with mock.patch.object(tempfile, "tempdir", scratch):
                        d = self.dialog([self.downloads], info=info, recognise=held, show=True)
                        self.wait(held.inside.is_set, "the unpacked tables")
                        made = os.listdir(scratch)
                        self.assertEqual([name.startswith("gazewake-add-") for name in made], [True], made)
                        self.assertEqual(sorted(p.name for p in Path(scratch).rglob("*.csv")), sorted(tables), "the tables are unpacked now")
                        before = ss.snapshot(self.tmp)
                        if way == "Cancel":
                            d.cancel_btn.click()
                            self.assertTrue(held.ended.wait(30))
                        else:
                            d.close_btn.click() if way == "the Close button" else d.close()
                            self.assertTrue(held.ended.is_set(), "closing waits for the work")
                            self.assertEqual(workers(), [])
                        self.assertEqual(os.listdir(scratch), [], "nothing unpacked stays")
                    self.assertEqual((ss.snapshot(self.tmp), d.table.rowCount()), (before, 0))
                    self.discard(d)

        def test_closing_while_places_are_checked_waits_for_it(self):
            plan = Spy(sa.plan, hold=lambda n: n == 2)
            d = self.full(plan=plan, show=True)
            self.tick(d, self.at(d, "gps"), False)
            self.wait(lambda: len(plan.calls) == 2 and plan.calls[1]["started"].is_set(), "the check")
            d.close_btn.click()
            self.assertTrue(plan.calls[1]["ended"].is_set())
            self.assertEqual((workers(), d.isVisible(), [name for name, _ in d.seen]), ([], False, ["finished"]))

        def test_a_result_that_arrives_after_closing_is_not_used(self):
            self.eye("a_eye.zip", "13:30")
            d = self.dialog([self.downloads], info=self.study())
            self.assertTrue(d._run.wait(30), "the work has ended, its result has not been handled yet")
            d.reject()
            pump(40)
            self.assertEqual(d.table.rowCount(), 0)

    # -------------------------------------------------------------------------------------------------------------------------- the screen
    class Screen(QtCase):
        def shown_fully(self, d, widget, state: str) -> None:
            r = QRect(widget.mapTo(d, QPoint(0, 0)), widget.size())
            self.assertTrue(d.rect().contains(r), f"{state}: {type(widget).__name__} {r} outside {d.rect()}")
            self.assertEqual(widget.visibleRegion().boundingRect().size(), widget.size(), f"{state}: cut off {type(widget).__name__} {r}")
            if isinstance(widget, QAbstractButton):
                self.assertGreaterEqual(widget.width(), widget.sizeHint().width(), widget.text())
                self.assertGreaterEqual(widget.height(), widget.sizeHint().height() - 4, widget.text())
            if isinstance(widget, QLabel) and widget.wordWrap() and widget.text():
                self.assertGreaterEqual(widget.height(), widget.heightForWidth(widget.width()), f"{state}: {widget.text()}")

        def check(self, d, state: str) -> None:
            for size in ((890, 600), (895, 432), ad.MIN_SIZE):
                d.resize(*size)
                pump(20)
                self.assertEqual((d.width(), d.height()), size, state)
                wanted = [d.intro, d.files_btn, d.folder_btn, d.message, d.add_btn, d.close_btn]
                if d.progress_row.isVisible():
                    wanted += [d.progress, d.progress_label, d.cancel_btn]
                if d.table.isVisible():
                    wanted += [d.table, d.details]
                    self.assertEqual(d.table.horizontalScrollBar().maximum(), 0, f"{state} {size}: a column is out of reach")
                    self.assertGreaterEqual(d.table.viewport().height(), 2 * ad.ROW_H, f"{state} {size}")
                    self.assertGreaterEqual(d.details.height(), 70, f"{state} {size}")
                    self.assertEqual(d.details.horizontalScrollBar().maximum(), 0, f"{state} {size}")
                    self.assertGreaterEqual(d.table.columnWidth(ad.COL_FILE), 110, f"{state} {size}")
                else:
                    wanted.append(d.empty)
                for widget in wanted:
                    self.shown_fully(d, widget, f"{state} {size}")
                boxes = [QRect(w.mapTo(d, QPoint(0, 0)), w.size()) for w in wanted]
                for i, a in enumerate(boxes):
                    for b in boxes[i + 1:]:
                        self.assertFalse(a.intersects(b), f"{state} {size}: {a} over {b}")

        def test_everything_needed_can_be_reached_on_small_screens_in_every_state(self):
            info = self.study()
            paths = self.mixed()
            recognise = Spy(sa.recognise, hold=lambda n: n == 1)
            held = HeldCopy("a_eye.zip")
            d = self.dialog(info=info, recognise=recognise, copy=held, show=True)
            self.check(d, "empty")
            d.add_paths([str(p) for p in paths])
            self.wait(lambda: recognise.calls and recognise.calls[0]["started"].is_set(), "the look")
            self.check(d, "looking")
            recognise.calls[0]["release"].set()
            self.settle(d)
            self.check(d, "listed")
            for number in range(d.table.rowCount()):
                self.select(d, number)
                d.resize(895, 432)
                pump(20)
                box = d.table.visualItemRect(d.table.item(number, ad.COL_STATUS))
                self.assertTrue(d.table.viewport().rect().intersects(box), f"row {number} cannot be scrolled to")
            self.tick(d, self.at(d, "gps"), False)
            self.settle(d)
            d.add()
            self.wait(held.inside.is_set, "the copy")
            self.check(d, "copying")
            held.release.set()
            self.settle(d)
            self.check(d, "added")

        def test_a_long_refusal_and_a_long_path_never_widen_the_window(self):
            long = self.tmp / ("a very long made-up folder name " * 3).strip() / "study"
            long.mkdir(parents=True)
            (long / "holiday.txt").write_text("x", encoding="ascii")
            self.eye()
            d = self.dialog([self.downloads], folder=long, show=True)
            self.settle(d)
            self.check(d, "refused")
            self.assertEqual(d.folder_label.text(), f"Study folder: {long}")

        def test_the_selected_row_stays_in_view_when_the_window_gets_smaller(self):
            d = self.full(show=True)
            evening = self.at(d, "gps")
            d.resize(895, 432)
            pump(30)
            where = d.table.visualItemRect(d.table.item(evening, ad.COL_FILE))
            self.assertTrue(d.table.viewport().rect().contains(where), where)

        def test_the_dialog_fits_the_screen_it_opens_on(self):
            for screen, widest, highest in (("2560x1440", 1100, 680), ("1366x768@1.5", 911, 472), ("1024x600", 1024, 560)):
                with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": screen}):
                    d = self.dialog(info=None)
                    self.assertLessEqual(d.width(), widest, screen)
                    self.assertLessEqual(d.height(), highest, screen)
            self.assertLessEqual((ad.MIN_SIZE[0], ad.MIN_SIZE[1]), (860, 400))
            d = self.full(show=True)
            self.assertLessEqual(d.minimumSizeHint().width(), ad.MIN_SIZE[0])
            self.assertLessEqual(d.minimumSizeHint().height(), ad.MIN_SIZE[1])

        def test_both_themes_and_an_empty_box_that_is_seen_in_both(self):
            d = self.full(show=True)
            eye = self.at(d, "eye")
            self.tick(d, eye, False)
            self.settle(d)
            seen = []
            for name, tokens in (("light", theme.LIGHT), ("dark", theme.DARK)):
                self.themes.set_choice(name)
                pump(20)
                self.assertIn(tokens.panel, d.styleSheet())
                self.assertIn("QPushButton[primary=\"true\"]:disabled", d.styleSheet(), "a button that cannot be pressed does not look as if it could")
                d.table.setCurrentCell(self.at(d, "air"), ad.COL_FILE)
                pump(20)
                d.table.scrollToItem(d.table.item(eye, ad.COL_ADD))
                pump(20)
                picture = d.table.viewport().grab(d.table.visualItemRect(d.table.item(eye, ad.COL_ADD))).toImage()
                strongest = max(theme.contrast_ratio(QColor(picture.pixel(x, y)).name(), tokens.panel)
                                for x in range(picture.width()) for y in range(picture.height()))
                self.assertGreater(strongest, 3.0, f"{name}: the empty box is hardly seen")
                seen.append(d.table.item(eye, ad.COL_STATUS).icon().pixmap(22, 16).toImage())
            self.assertNotEqual(seen[0], seen[1], "the marks take the colours of the theme")

        def test_every_text_on_the_screen_is_plain(self):
            d = self.full(show=True)
            texts = []

            def gather():
                texts.append(d.windowTitle())
                for w in d.findChildren(QWidget):
                    if isinstance(w, (QLabel, QAbstractButton)):
                        texts.extend((w.text(), w.toolTip()))
                    texts.extend((w.accessibleName(), w.toolTip()))
                for number in range(d.table.rowCount()):
                    texts.extend(d.table.item(number, c).text() for c in range(d.table.columnCount()))
                    texts.extend((d.table.item(number, 0).toolTip(), self.select(d, number)))
                    for box in (b for b in d._boxes[number] if b is not None):
                        texts.extend(self.words(box))
            gather()
            self.tick(d, self.at(d, "gps"), False)
            self.settle(d)
            gather()
            d.add()
            self.settle(d)
            texts.append(d.details.toPlainText())
            gather()
            plain = [t.replace(str(self.tmp), "") for t in texts if t]
            self.assertGreater(len(set(plain)), 60)
            self.assertEqual(contract.check_banned_words(plain), [])
            for text in plain:
                self.assertTrue(text.isascii(), text)
                for jargon in ("UTC", "offset", "JSON", "timestamp", "None", "Traceback", "epoch", "thread", "scan", "SHA"):
                    self.assertNotIn(jargon, text, text)

        def test_when_a_file_was_recorded(self):
            at = base.at

            def said(start, end, date=None):
                return ad.when_text(sa.Item("gps", [], start_s=start, end_s=end, date=date), "Europe/Vienna")
            self.assertEqual(said(at("10:00"), at("10:14")), "4 Mar, 10:00-10:14")
            self.assertEqual(said(at("23:00"), at("23:00") + 3600), "4 Mar, 23:00-24:00")
            self.assertEqual(said(at("23:50"), at("00:20", "2031-03-05")), "4 Mar to 5 Mar")
            self.assertEqual(said(None, None, "2031-03-05"), "5 Mar")
            self.assertEqual(said(None, None), "-")
            self.assertEqual(said(0, 60), "1 Jan 1970, 01:00-01:01", "a year that cannot be right is shown")

    # -------------------------------------------------------------------------------------------------------------------------- found in the review
    class NothingElseThanShown(QtCase):
        def two_gps(self, **options):
            info = self.study()
            self.eye("a_eye.zip", "13:30")
            self.gps("b_evening.gpx", "17:00", seed=5)
            d = self.dialog([self.downloads], info=info, show=True, **options)
            self.settle(d)
            return d

        def test_an_open_list_does_not_change_under_the_pointer(self):
            d = self.two_gps()
            number = self.at(d, "gps")
            box = self.box(d, number)
            shown = self.words(box)
            box.showPopup()
            pump(20)
            self.assertTrue(box.view().isVisible())
            d._rows[number].people = ["P00", *d._rows[number].people]      # a plan arrives that offers other entries
            d._fill_rows()
            pump(20)
            self.assertEqual(self.words(box), shown)
            place = shown.index("P01")
            QTest.mouseClick(box.view().viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                             box.view().visualRect(box.view().model().index(place, 0)).center())
            pump(50)
            self.settle(d)
            self.assertFalse(box.view().isVisible())
            self.assertEqual((d._choices[number][0], box.currentText()), ("P01", "P01"))

        def test_a_list_that_is_closed_without_a_choice_gets_what_arrived(self):
            d = self.two_gps()
            number = self.at(d, "gps")
            box = self.box(d, number)
            box.showPopup()
            pump(20)
            d._rows[number].people = ["P00", *d._rows[number].people]
            d._fill_rows()
            self.assertNotIn("P00", self.words(box))
            box.hidePopup()
            pump(50)
            self.assertIn("P00", self.words(box))
            self.assertEqual(d._choices, {})

        def test_a_pick_that_cannot_be_taken_is_not_left_standing_in_the_box(self):
            recognise = Spy(sa.recognise, hold=lambda n: n == 2)
            d = self.two_gps(recognise=recognise)
            number = self.at(d, "gps")
            box = self.box(d, number)
            before = box.currentText()
            self.assertTrue(d.add_paths([self.downloads]))                    # a look begins while a list may still be open
            self.wait(lambda: len(recognise.calls) == 2 and recognise.calls[1]["started"].is_set(), "the second look")
            self.pick(d, number, "P01")
            self.assertTrue(d.cancel())
            self.settle(d)
            self.assertEqual((box.currentText(), d._choices), (before, {}))

        def test_nothing_is_added_when_the_list_changed_while_adding_began(self):
            d = self.two_gps()
            eye = self.at(d, "eye")
            gps = self.at(d, "gps")
            self.pick(d, gps, "P01")
            self.settle(d)
            self.assertTrue(d.can_add())

            def meanwhile():
                self.pick(d, gps, None)
                self.pick(d, gps, "P02")
                self.settle(d)
                self.assertTrue(d.can_add(), (self.status(d, gps), self.status(d, eye)))

            d.adding.connect(meanwhile)
            before = ss.snapshot(self.tmp)
            self.assertFalse(d.add())
            self.assertEqual(ss.snapshot(self.tmp), before)
            self.assertFalse(d.changed_files)

        def test_the_button_counts_a_file_that_two_rows_bring_once(self):
            info = self.study()
            self.write_all("a", base.wrist_tables("", base.at("13:30"), streams=ss.WRIST_STREAMS[:2], prefix="one"))
            self.write_all("b", base.wrist_tables("", base.at("13:30"), streams=[ss.WRIST_STREAMS[0], ("met", "met")], prefix="two"))
            d = self.dialog([self.downloads / "a", self.downloads / "b"], info=info)
            self.settle(d)
            for number in (0, 1):
                self.pick(d, number, "P02")
                self.settle(d)
            self.assertEqual((d.add_btn.text(), d.files_to_add()), ("Add 3 files", 3))
            self.assertTrue(d.add())
            self.settle(d)
            self.assertEqual(d.report.files_added, 3)

        def test_a_saved_time_change_is_said_beside_the_row(self):
            self.study(gps=False)
            study_corrections.add(str(self.root), "gps", D1, "P02", -3600, "a made-up late clock")
            info = study_scan.scan_study(str(self.root))
            self.gps("b_evening.gpx", "17:00", seed=5)
            self.band("c_band", "band-P02", "13:30")
            d = self.dialog([self.downloads], info=info, show=True)
            self.settle(d)
            number = self.at(d, "gps")
            self.pick(d, number, "P02")
            self.settle(d)
            self.assertEqual(self.status(d, number), "Ready")
            self.assertIn("A saved time change applies to a file here: select its row to read about it.", d.message.text())
            said = self.select(d, number)
            self.assertIn("A saved time change applies to this file too", said)
            self.assertIn("A saved time change applies to this file too", d.table.item(number, ad.COL_STATUS).toolTip())
            self.assertNotIn("A saved time change", self.select(d, self.at(d, "wrist")))


if __name__ == "__main__":
    unittest.main()
