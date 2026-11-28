"""What the screens of a study save and what they leave as it is (gazewake_qt/study_exportui.py, study_window.py, study_compare.py): the question before a
table replaces a file, the apostrophe that "Compare values" puts before a text that starts with a minus sign, and what
"Compare values" makes of a settings file that remembers one of the two running totals, which it does not offer.

Everything is made up while the tests run (days in 2031, participants P01 and so on) and lives in temporary folders; every settings file is there too. Qt runs
offscreen only: the save dialog is replaced, and every question is answered by the test. The rules of the data layer itself are in tests/test_study_store.py.

Run (default Python: the rules about the file run, the Qt tests skip):   python -I -B -X utf8 tests/test_study_saving.py
Run (the virtual environment of the desktop app, everything):            <venv>/Scripts/python.exe -I -B -X utf8 tests/test_study_saving.py
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import test_study_window as base  # noqa: E402  (sets up the paths and the offscreen platform)
import test_study_compare as tables  # noqa: E402  (made-up per-minute tables)
from gazewake_qt import study_db, study_stats  # noqa: E402

setUpModule, tearDownModule = base.setUpModule, base.tearDownModule
CUM, WORN, HEART, STEPS = "gps_cum_dist_m", "emp_min_worn", "emp_hr_clean", "emp_steps"
OLD = b"made up: an earlier file\n"


def files_in(folder: Path) -> dict:
    return {name: (folder / name).read_bytes() for name in sorted(os.listdir(folder))}


def folder_with(*names) -> Path:
    """A new folder that holds earlier files of these names."""
    folder = base.fresh("saved")
    folder.mkdir()
    for name in names:
        (folder / name).write_bytes(OLD)
    return folder


class Asked:
    """Stands for the question about files that are there already: what it was asked, and its answer. `meanwhile()` happens while it is on the screen."""

    def __init__(self, answer: bool = True, meanwhile=None):
        self.answer, self.meanwhile, self.questions = answer, meanwhile, []

    def __call__(self, parent, files) -> bool:
        self.questions.append([os.path.basename(f) for f in files])
        if self.meanwhile is not None:
            self.meanwhile(parent)
        return self.answer


class SourceRules(unittest.TestCase):
    def test_the_new_file_is_ascii_with_lf_line_ends_and_small(self):
        raw = (ROOT / "tests" / "test_study_saving.py").read_bytes()
        self.assertNotIn(b"\r", raw)
        raw.decode("ascii")
        self.assertLess(len(raw), 200_000)
        self.assertLessEqual(max(len(line) for line in raw.split(b"\n")), 160)


if base.HAVE_QT:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    from gazewake_qt import study_compare as sc
    from gazewake_qt import study_export, study_exportui, ui_memory
    from gazewake_qt import study_window as sw

    pump = base.pump

    def answer_the_box(case, how: str, seen: list) -> None:
        """Answer the real question when it is on the screen: "enter", "escape", "close", or the name of a button."""
        def act(tries: int = 500) -> None:
            box = next((w for w in case.app.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()), None)
            if box is None:
                if tries:
                    QTimer.singleShot(10, lambda: act(tries - 1))
                return
            buttons = {b.text(): b for b in box.buttons()}
            seen.append((box.windowTitle(), box.text(), box.textFormat(), sorted(buttons), box.defaultButton().text(), box.escapeButton().text(),
                         box.focusWidget().text()))
            if how == "enter":
                QTest.keyClick(box.focusWidget(), Qt.Key.Key_Return)
            elif how == "escape":
                QTest.keyClick(box, Qt.Key.Key_Escape)
            elif how == "close":
                box.close()
            else:
                buttons[how].click()
            if box.isVisible():                                          # an answer that did nothing must not leave the test waiting for ever
                seen.append("still open")
                buttons["Replace"].click()
        QTimer.singleShot(0, act)

    # -------------------------------------------------------------------------------------------------------------------------- the question itself
    class TheQuestion(tables.QtCase):
        def test_enter_escape_and_closing_do_not_replace_and_only_the_button_replace_does(self):
            files = [os.path.join("made up", "t.csv"), os.path.join("made up", "t_notes.txt")]
            for how, expected in (("enter", False), ("escape", False), ("close", False), ("Do not replace", False), ("Replace", True)):
                with self.subTest(how):
                    seen: list = []
                    answer_the_box(self, how, seen)
                    self.assertIs(study_exportui.ask_replace(None, files), expected)
                    self.assertEqual(len(seen), 1, seen)
                    title, text, text_format, buttons, default, escape, focus = seen[0]
                    self.assertEqual((buttons, default, escape, focus), (["Do not replace", "Replace"], "Do not replace", "Do not replace", "Do not replace"))
                    self.assertEqual((title, text_format), ("GazeWake - replace files?", Qt.TextFormat.PlainText))
                    for part in ("These files are already in the folder that you chose", "t.csv\nt_notes.txt", "Replace them?"):
                        self.assertIn(part, text)
                    self.assertNotIn("made up", text, "the names, not the place")

        def test_one_file_is_asked_about_in_the_singular(self):
            seen: list = []
            answer_the_box(self, "escape", seen)
            self.assertFalse(study_exportui.ask_replace(None, [os.path.join("made up", "<b>t<br>_notes.txt")]))
            self.assertEqual(seen[0][0], "GazeWake - replace a file?")
            for part in ("This file is already in the folder", "<b>t<br>_notes.txt", "Replace it?"):
                self.assertIn(part, seen[0][1])

    # -------------------------------------------------------------------------------------------------------------------------- "Export table..."
    class ExportTableAsks(base.JobCase):
        def exporting(self, path, ask, **kw):
            """A study window that was asked to export to `path`; the job is a stand-in that notes what it was given."""
            self.calls: list = []

            def export(info, where, style, progress=None, cancelled=None, gate=None, **more):
                self.calls.append((where, more))
                return where, where + " notes"
            w = self.window(choose_style=lambda *_a: "standard", choose_save=lambda *_a: str(path), ask_replace=ask, export=export, **kw)
            started = w.export_table()
            self.settle(w)
            return w, started

        def agreed(self, folder: Path) -> list:
            """The names of the files that the job was told it may replace; each of them lies in `folder`."""
            (_, more), = self.calls
            replace = more.get("replace", ())
            self.assertTrue(all(study_export.same_file_name(f, folder / os.path.basename(f)) for f in replace), replace)
            return sorted(os.path.basename(f).lower() for f in replace)

        def test_where_nothing_is_nothing_is_asked_and_nothing_may_be_replaced(self):
            folder = folder_with("other.csv")
            ask = Asked()
            _, started = self.exporting(folder / "t.csv", ask)
            self.assertTrue(started)
            self.assertEqual((ask.questions, self.calls), ([], [(str(folder / "t.csv"), {})]))

        def test_the_table_that_the_save_dialog_handed_back_is_asked_about_too_in_every_spelling(self):
            folder = folder_with("t.csv")
            table = str(folder / "t.csv")
            spellings = [table, table.replace(os.sep, "/")] + ([str(folder / "T.CSV")] if os.name == "nt" else [])
            for given in spellings:
                with self.subTest(given=given):
                    ask = Asked(False)
                    _, started = self.exporting(given, ask)
                    self.assertFalse(started)
                    self.assertEqual(([[n.lower() for n in q] for q in ask.questions], self.calls), ([["t.csv"]], []))
                    ask = Asked()
                    _, started = self.exporting(given, ask)
                    self.assertTrue(started)
                    self.assertEqual((len(ask.questions), self.agreed(folder)), (1, ["t.csv"]))

        def test_an_earlier_table_and_its_notes_are_asked_about_in_one_question(self):
            folder = folder_with("t.csv", "t_notes.txt")
            ask = Asked()
            _, started = self.exporting(folder / "t.csv", ask)
            self.assertTrue(started)
            self.assertEqual((ask.questions, self.agreed(folder)), ([["t.csv", "t_notes.txt"]], ["t.csv", "t_notes.txt"]))
            folder = folder_with("t_notes.txt")                              # also when the table is new
            ask = Asked()
            self.exporting(folder / "t.csv", ask)
            self.assertEqual((ask.questions, self.agreed(folder)), ([["t_notes.txt"]], ["t_notes.txt"]))

        def test_a_name_that_gets_its_ending_afterwards_asks_about_every_file_in_one_question(self):
            for there, given, named in ((("t.csv", "t_notes.txt"), "t", ["t.csv", "t_notes.txt"]), (("t.csv",), "t", ["t.csv"]),
                                        (("t.txt", "t.txt.csv"), "t.txt", ["t.txt.csv"])):
                with self.subTest(given=given, there=there):
                    folder = folder_with(*there)
                    ask = Asked()
                    self.exporting(folder / given, ask)
                    self.assertEqual((ask.questions, self.agreed(folder)), ([named], sorted(named)))

        def test_no_writes_nothing_and_says_so(self):
            folder = folder_with("t.csv", "t_notes.txt")
            w, started = self.exporting(folder / "t", Asked(False))
            self.assertFalse(started)
            self.assertEqual((self.calls, w.job, w.message.text()), ([], None, sw.EXPORT_NOT_REPLACED))
            self.assertIn("nothing was written", w.message.text())
            self.assertEqual(files_in(folder), {"t.csv": OLD, "t_notes.txt": OLD})
            self.assertEqual(self.usable(w), [True, True, True])

        def test_the_question_comes_before_the_preparation_and_nothing_else_starts_meanwhile(self):
            folder = folder_with("t_notes.txt")
            seen = []

            def meanwhile(w):
                seen.append((len(self.calls), w.job, self.usable(w), w.export_table(), w.open_participant(), w.fix_time()))
            _, started = self.exporting(folder / "t.csv", Asked(meanwhile=meanwhile))
            self.assertTrue(started)
            self.assertEqual(seen, [(0, None, [False, False, False], False, False, False)])
            self.assertEqual(len(self.calls), 1)

        def test_a_study_that_changed_during_the_question_is_not_exported(self):
            folder = folder_with("t_notes.txt")
            other = base.made_up_study(str(base.fresh("changed meanwhile")))

            def meanwhile(w):
                w._scan = base.returns(other)
                w.open_folder(other.root)
                self.settle(w)
            w, started = self.exporting(folder / "t.csv", Asked(meanwhile=meanwhile))
            self.assertEqual((started, self.calls, files_in(folder)), (False, [], {"t_notes.txt": OLD}))
            self.assertIn("The table was not exported, because the study changed meanwhile.", w.message.text())

        def test_a_place_that_is_refused_anyway_is_not_asked_about(self):
            info = base.made_up_study(str(base.fresh("study")))
            os.makedirs(info.data_folder)
            Path(info.data_folder, "t_notes.txt").write_bytes(OLD)
            ask = Asked()
            self.calls = []

            def export(info_, where, style, progress=None, cancelled=None, gate=None, **more):
                return study_export.export_csv(tables.plain_table(), where, style, info_, **more)
            w = self.window(info, choose_style=lambda *_a: "standard", choose_save=lambda *_a: os.path.join(info.data_folder, "t.csv"), ask_replace=ask,
                            export=export)
            self.assertTrue(w.export_table())
            self.settle(w)
            self.assertEqual(ask.questions, [])
            self.assertIn("cannot be saved in the folder that holds the study data", w.message.text())
            self.assertEqual(files_in(Path(info.data_folder)), {"t_notes.txt": OLD})

        def test_the_window_asks_with_the_real_question(self):
            folder = folder_with("t_notes.txt")
            seen: list = []
            answer_the_box(self, "escape", seen)
            w = self.window(choose_style=lambda *_a: "standard", choose_save=lambda *_a: str(folder / "t.csv"),
                            export=lambda *_a, **_k: self.fail("nothing is exported"))
            self.assertFalse(w.export_table())
            self.assertEqual((len(seen), w.message.text()), (1, sw.EXPORT_NOT_REPLACED))
            self.assertIn("t_notes.txt", seen[0][1])
            self.assertEqual(files_in(folder), {"t_notes.txt": OLD})

    class TheRealExport(base.RealStudy):
        """The button "Export table..." with the real jobs and the real data layer."""

        def exporting(self, path, ask):
            w = self.study(choose_style=lambda *_a: "standard", choose_save=lambda *_a: str(path), ask_replace=ask)
            started = w.export_table()
            self.settle(w)
            return w, started

        def test_a_second_export_under_the_same_name_asks_about_the_notes(self):
            self.good_clocks()
            folder = folder_with()
            ask = Asked()
            w, _ = self.exporting(folder / "t.csv", ask)
            self.assertEqual((ask.questions, sorted(os.listdir(folder))), ([], ["t.csv", "t_notes.txt"]), w.message.text())
            for name in os.listdir(folder):
                (folder / name).write_bytes(OLD)
            w, started = self.exporting(folder / "t.csv", Asked(False))
            self.assertEqual((started, files_in(folder)), (False, {"t.csv": OLD, "t_notes.txt": OLD}))
            w, started = self.exporting(folder / "t.csv", ask)
            self.assertEqual((started, ask.questions), (True, [["t.csv", "t_notes.txt"]]))
            self.assertIn("The table was saved", w.message.text())
            self.assertTrue((folder / "t.csv").read_bytes().startswith(b"participant,date,"))
            self.assertTrue((folder / "t_notes.txt").read_bytes().startswith(b"Notes on an exported study table"))
            self.assertEqual(sorted(os.listdir(folder)), ["t.csv", "t_notes.txt"])

        def test_a_file_that_appears_while_the_data_are_prepared_is_not_replaced(self):
            self.good_clocks()
            real = study_db.ensure_database
            for there, appearing, given in (((), "t.csv", "t.csv"), ((), "t_notes.txt", "t.csv"), (("t_notes.txt",), "t.csv", "t")):
                with self.subTest(appearing=appearing, there=there):
                    folder = folder_with(*there)

                    def meanwhile(*a, folder=folder, appearing=appearing, **k):
                        result = real(*a, **k)
                        (folder / appearing).write_bytes(b"appeared meanwhile\n")
                        return result
                    ask = Asked()
                    with mock.patch.object(study_db, "ensure_database", meanwhile):
                        w, started = self.exporting(folder / given, ask)
                    self.assertEqual((started, ask.questions), (True, [list(there)] if there else []))
                    for part in ("[!] The table could not be exported.", appearing, "already there", "Nothing was changed"):
                        self.assertIn(part, w.message.text())
                    self.assertEqual(files_in(folder), {**dict.fromkeys(there, OLD), appearing: b"appeared meanwhile\n"})

    # -------------------------------------------------------------------------------------------------------------------------- "Compare values"
    class CompareAsks(tables.QtCase):
        def comparing(self, folder: Path, given: str, ask, **kw):
            info = tables.made_up_info(base.fresh("study"))
            w = self.window(info=info, choose_save=lambda parent, start: str(folder / given), ask_replace=ask, **kw)
            self.on_tab(w, sc.TABLE)
            return w, info

        def test_where_nothing_is_nothing_is_asked(self):
            folder = folder_with()
            ask = Asked(False)
            w, _ = self.comparing(folder, "pairs.csv", ask)
            self.assertTrue(w.save_table())
            self.assertEqual((ask.questions, sorted(os.listdir(folder))), ([], ["pairs.csv", "pairs_notes.txt"]))

        def test_saving_again_asks_once_about_both_files_and_no_keeps_them(self):
            folder = folder_with("pairs.csv", "pairs_notes.txt")
            ask = Asked(False)
            w, _ = self.comparing(folder, "pairs.csv", ask)
            self.assertFalse(w.save_table())
            self.assertEqual((ask.questions, w.message.text()), ([["pairs.csv", "pairs_notes.txt"]], sc.NOT_REPLACED))
            self.assertIn("Nothing was saved", w.message.text())
            self.assertEqual(files_in(folder), {"pairs.csv": OLD, "pairs_notes.txt": OLD})
            ask.answer = True
            self.assertTrue(w.save_table())
            self.assertEqual(len(ask.questions), 2)
            self.assertTrue((folder / "pairs.csv").read_bytes().lstrip(b"\xef\xbb\xbf").startswith(b"participant"))
            self.assertTrue((folder / "pairs_notes.txt").read_bytes().startswith(b"Notes on an exported study table"))

        def test_a_name_without_the_ending_asks_before_the_file_of_the_longer_name_is_replaced(self):
            folder = folder_with("pairs.csv")
            ask = Asked(False)
            w, _ = self.comparing(folder, "pairs", ask)
            self.assertFalse(w.save_table())
            self.assertEqual((ask.questions, files_in(folder)), ([["pairs.csv"]], {"pairs.csv": OLD}))
            ask.answer = True
            self.assertTrue(w.save_table())
            self.assertEqual(sorted(os.listdir(folder)), ["pairs.csv", "pairs_notes.txt"])
            self.assertNotEqual((folder / "pairs.csv").read_bytes(), OLD)

        def test_a_file_that_appears_during_the_question_is_not_replaced(self):
            folder = folder_with("pairs_notes.txt")
            ask = Asked(meanwhile=lambda _w: (folder / "pairs.csv").write_bytes(b"appeared meanwhile\n"))
            w, _ = self.comparing(folder, "pairs", ask)
            self.assertFalse(w.save_table())
            for part in ("[!] The table could not be saved.", "pairs.csv", "already there"):
                self.assertIn(part, w.message.text())
            self.assertEqual(files_in(folder), {"pairs.csv": b"appeared meanwhile\n", "pairs_notes.txt": OLD})

        def test_numbers_that_change_during_the_question_are_not_saved(self):
            folder = folder_with("pairs_notes.txt")
            info = tables.made_up_info(base.fresh("study"))
            ask = Asked(meanwhile=lambda w: w.set_table(tables.plain_table(), info=info))
            w = self.window(info=info, choose_save=lambda parent, start: str(folder / "pairs.csv"), ask_replace=ask)
            self.on_tab(w, sc.TABLE)
            self.assertFalse(w.save_table())
            self.assertIn("the numbers changed", w.message.text())
            self.assertEqual(files_in(folder), {"pairs_notes.txt": OLD})

        def test_the_window_asks_with_the_real_question(self):
            folder = folder_with("pairs_notes.txt")
            info = tables.made_up_info(base.fresh("study"))
            w = self.window(info=info, choose_save=lambda parent, start: str(folder / "pairs.csv"))
            self.on_tab(w, sc.TABLE)
            seen: list = []
            answer_the_box(self, "enter", seen)
            self.assertFalse(w.save_table())
            self.assertEqual((len(seen), w.message.text(), files_in(folder)), (1, sc.NOT_REPLACED, {"pairs_notes.txt": OLD}))

    class AMinusSignInCompareValues(tables.QtCase):
        def table(self):
            """Made-up minutes whose time is a text that starts with a minus sign, with two values below zero."""
            return tables.table_of([tables.row("P01", tables.T0 + 60 * i, time_local="-1+1" if i == 0 else f"-{i}", emp_skin_temp_c=-0.4 - i,
                                               atmo_temp_c=-12.5 + i) for i in range(12)])

        def test_the_saved_table_and_copy_guard_the_text_and_leave_the_numbers(self):
            info = tables.made_up_info(base.fresh("study"))
            folder = folder_with()
            for index, (kind, between, point) in enumerate((("excel", ";", ","), ("standard", ",", "."))):
                with self.subTest(kind):
                    w = self.window(self.table(), info=info, choose_save=lambda *_a, kind=kind: str(folder / f"{kind}.csv"))
                    w.set_pair("emp_skin_temp_c", "atmo_temp_c")
                    self.on_tab(w, sc.TABLE)
                    w.kind_box.setCurrentIndex(index)
                    first = between.join(("P01", "'-1+1", f"-0{point}4", f"-12{point}5"))
                    second = between.join(("P01", "'-1", f"-1{point}4", f"-11{point}5"))
                    self.assertTrue(w.save_table())
                    self.assertEqual((folder / f"{kind}.csv").read_text(encoding="utf-8-sig").splitlines()[1:3], [first, second])
                    self.assertTrue(w.copy_table())
                    data = QGuiApplication.clipboard().mimeData()
                    self.assertEqual(data.text().splitlines()[1:3], [first, second])
                    cells = f"<tr><td>P01</td><td>&#x27;-1+1</td><td>-0{point}4</td><td>-12{point}5</td></tr>"
                    self.assertIn(cells, data.html())
                    w.lag_box.setValue(1)                                     # the time of the second value is a text too
                    self.assertTrue(w.copy_table())
                    self.assertEqual(QGuiApplication.clipboard().text().splitlines()[1],
                                     between.join(("P01", "'-1+1", f"-0{point}4", f"-11{point}5", "'-1")))

    # -------------------------------------------------------------------------------------------------------------------------- the running totals
    class RememberedRunningTotals(tables.QtCase):
        def table(self):
            return tables.lively_table(names=study_stats.DEFAULT_OVERVIEW + (CUM, WORN))

        def compare(self, ini=None):
            memory = ui_memory.UiMemory.for_path(ini) if ini is not None else None
            w = self.window(self.table(), ui_memory=memory)
            pump()
            return w

        def kept(self, **values) -> Path:
            """A settings file that remembers these choices of "Compare values"."""
            ini = base.fresh("totals.ini")
            memory = ui_memory.UiMemory.for_path(ini)
            for name, value in values.items():
                memory.put_data(f"compare/{name}", value) if isinstance(value, list) else memory.put(f"compare/{name}", value)
            return ini

        def test_they_are_not_offered_although_the_table_has_them(self):
            w = self.compare()
            self.assertTrue({CUM, WORN} <= {c.name for c in w.table.columns} and all(CUM in r and WORN in r for r in w.table.rows))
            for column in (CUM, WORN):
                self.assertNotIn(column, w.by_column)
                self.assertNotIn(column, w.value_items())
                self.assertEqual((w.a_box.findData(column), w.b_box.findData(column)), (-1, -1))
            self.assertIn(HEART, w.value_items())

        def test_a_remembered_pair_with_one_of_them_gives_the_usual_pair_also_on_the_table_tab(self):
            usual = self.compare().pair()
            self.assertEqual(usual, ("gps_speed_ms", HEART))
            for pair in ([CUM, STEPS], [STEPS, WORN], [CUM, WORN], [WORN, CUM]):
                with self.subTest(pair=pair):
                    w = self.compare(self.kept(pair=pair, tab=sc.TABLE, sort=[3, 1]))
                    self.assertEqual((w.pair(), w.tabs.currentIndex()), (usual, sc.TABLE))
                    self.assertTrue(w.model.rows and w.copy_btn.isEnabled())
                    self.assertEqual([r.second for r in w.model.rows], sorted((r.second for r in w.model.rows), reverse=True))

        def test_remembered_ticks_of_them_give_a_sensible_overview(self):
            usual = self.compare().overview_values()
            self.assertEqual(len(usual), len(study_stats.DEFAULT_OVERVIEW))
            for ticks, shown in (([CUM, WORN], usual), ([CUM], usual), ([WORN], usual), ([CUM, HEART], usual), ([CUM, HEART, STEPS], [HEART, STEPS]),
                                 ([HEART], [HEART]), ([], [])):
                with self.subTest(ticks=ticks):
                    w = self.compare(self.kept(overview=ticks))
                    self.assertEqual(sorted(w.overview_values()), sorted(shown))

        def test_the_next_choice_no_longer_keeps_them(self):
            ini = self.kept(overview=[CUM, HEART, STEPS, WORN, "a_value_of_another_table"])
            w = self.compare(ini)
            w.set_overview_values([HEART])
            self.assertEqual(ui_memory.UiMemory.for_path(ini).get_data("compare/overview"), ["a_value_of_another_table", HEART])
            ini = self.kept(overview=[CUM, HEART, STEPS])
            w = self.compare(ini)
            w.set_overview_values([HEART])
            w.close()
            self.assertEqual(self.compare(ini).overview_values(), [HEART], "the one value that was ticked last")

else:
    class NeedsPySide6(unittest.TestCase):
        @unittest.skip("PySide6 is not installed here: the screens are tested with the virtual environment of the desktop app")
        def test_the_screens_need_pyside6(self):
            pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
