"""What the person changes in the study window, in "Compare values" and in the study dialogs (Fix time, Add data, Export table) is still there the next time
(gazewake_qt/study_window.py, study_compare.py, study_fix.py, study_adddialog.py, study_exportui.py with ui_memory.py). The viewer has tests/test_ui_memory.py.

Everything is made up while the test runs and lives in a temporary folder: every window gets a settings file there (or none), GAZEWAKE_HOME points there too,
and no file dialog is ever opened (the choosers are replaced, Qt's own are made to fail). The windows are offscreen on virtual screens. Changes are made the way
a person makes them (clicks, keys, mouse drags; a window is moved and sized with setGeometry and resize, as there is no frame to drag offscreen), then the
window is closed and a new one is made on the same settings file. Waits are on a condition with a limit.

Run:   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_ui_memory_study.py        (without PySide6 only the check of the files runs)
"""
import gc
import os
import stat
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_study_window as base  # noqa: E402  (sets up the paths and the offscreen platform)
from gazewake_qt import study_add as sa  # noqa: E402
from gazewake_qt import study_jobs  # noqa: E402
from gazewake_qt.study_model import StudyTable  # noqa: E402

HAVE_QT = base.HAVE_QT
setUpModule, tearDownModule = base.setUpModule, base.tearDownModule
SMALL = "1366x768@1.5"                                                 # 910 x 512 in the sizes of the program
JUNK = ("banana", "", "1", "true", "[1, 2]", "{\"v\": 1, \"d\": ", "{\"v\": 2, \"d\": []}", "{\"v\": 1, \"d\": null}", "{\"v\": 1, \"d\": 7}",
        "{\"v\": 1, \"d\": \"x\"}", "{\"v\": 1, \"d\": []}", "{\"v\": 1, \"d\": {}}", "{\"v\": 1, \"d\": [null, 5]}", "{\"v\": 1, \"d\": [[1], [2]]}",
        "{\"v\": 1, \"d\": {\"folder\": 5, \"pid\": [], \"day\": null}}", "{\"v\": 1, \"d\": {\"rect\": \"x\", \"size\": [0, -1], \"0\": 99999999}}",
        "{\"v\": 1, \"d\": {\"folder\": \"a\\u0000b\", \"pid\": \"P02\", \"day\": \"x\"}}", "x" * 5000)


class SourceRules(unittest.TestCase):
    def test_the_new_file_is_ascii_with_lf_line_ends_and_small(self):
        raw = (ROOT / "tests" / "test_ui_memory_study.py").read_bytes()
        self.assertNotIn(b"\r", raw)
        raw.decode("ascii")
        self.assertLess(len(raw), 200_000)
        self.assertLessEqual(max(len(line) for line in raw.split(b"\n")), 160)


if HAVE_QT:
    from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, QSettings, Qt, QTimer, Signal
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

    import test_study_compare as tables  # noqa: E402  (made-up per-minute tables)
    from gazewake_qt import study_adddialog as ad
    from gazewake_qt import study_compare as sc
    from gazewake_qt import study_exportui, study_fix, ui_memory
    from gazewake_qt import study_window as sw

    _TICK = threading.Event()                                            # never set: waiting for it lets the worker threads run
    at, pump, SUMMER, WINTER = base.at, base.pump, base.SUMMER, base.WINTER
    DAY_VIEW = (at(SUMMER, 0), at(SUMMER, 0) + 86400)
    P01_WALK = (at(SUMMER, 9, 40), at(SUMMER, 10, 4, 1))
    P02_START = (at(SUMMER, 13, 55), at(SUMMER, 14, 25))

    def wait(condition, what: str = "the condition", seconds: float = 30.0) -> None:
        until = time.monotonic() + seconds
        while True:
            pump()
            if condition():
                return
            if time.monotonic() > until:
                raise AssertionError(f"waited too long for {what}")
            _TICK.wait(0.005)

    def delete_what_was_closed() -> None:
        gc.collect()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        pump()

    def turn(milliseconds: int = 60) -> None:
        """Let the program deal with what was done."""
        until = time.monotonic() + milliseconds / 1000.0
        pump()
        while time.monotonic() < until:
            _TICK.wait(0.005)
            pump()

    def send_at(widget, kind, where: QPoint) -> None:
        """A mouse event at the place `where` of the screen, handed to `widget` (the pointer of the PC does not move)."""
        left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        types_ = {"press": QEvent.Type.MouseButtonPress, "move": QEvent.Type.MouseMove, "release": QEvent.Type.MouseButtonRelease}
        ev = QMouseEvent(types_[kind], QPointF(widget.mapFromGlobal(where)), QPointF(where), none if kind == "move" else left,
                         none if kind == "release" else left, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, ev)

    def drag(widget, start: QPoint, dx: int, dy: int = 0) -> None:
        begin = widget.mapToGlobal(start)
        send_at(widget, "press", begin)
        for step in (1, 2, 3, 4):
            send_at(widget, "move", begin + QPoint(dx * step // 4, dy * step // 4))
            pump()
        send_at(widget, "release", begin + QPoint(dx, dy))
        turn(20)

    def drag_column(header, column: int, dx: int) -> None:
        """Drag the right border of a column of a header."""
        border = QPoint(header.sectionViewportPosition(column) + header.sectionSize(column) - 2, header.height() // 2)
        drag(header.viewport(), border, dx)

    def click_section(header, column: int) -> None:
        middle = QPoint(header.sectionViewportPosition(column) + header.sectionSize(column) // 2, header.height() // 2)
        QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, middle)
        pump()

    def key(widget, *keys) -> None:
        widget.setFocus()
        for each in keys:
            QTest.keyClick(widget, each)
        pump()

    def click(widget) -> None:
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        pump()

    def settings_of(ini) -> QSettings:
        return QSettings(str(ini), QSettings.Format.IniFormat)

    def kept_names(ini) -> list:
        return sorted(k for k in settings_of(ini).allKeys() if k.startswith("ui/"))

    def memory_of(ini) -> "ui_memory.UiMemory":
        return ui_memory.UiMemory.for_path(ini)

    def write_ini(ini, values: dict) -> None:
        q = settings_of(ini)
        for name, value in values.items():
            q.setValue(name, value)
        q.sync()

    def keepers_of(widget, kind) -> list:
        return [c for c in widget.findChildren(QObject) if isinstance(c, kind)]

    def window_keeper(widget):
        found = keepers_of(widget, ui_memory.WindowKeeper)
        return found[0] if found else None

    class FakeAdd(QDialog):
        """Stands for the "Add data" dialog: the test says what was added."""
        adding = Signal()
        added = Signal(object)

        def __init__(self, folder, info, parent, paths):
            super().__init__(parent)
            self.changed_files = False

        def add_paths(self, paths):
            return True

    class MemoryCase(base.QtCase):
        def setUp(self):
            self.addCleanup(delete_what_was_closed)                       # runs last: windows that pile up would slow every later test
            super().setUp()
            for name in ("getOpenFileName", "getOpenFileNames", "getExistingDirectory", "getSaveFileName", "exec"):
                patch = mock.patch.object(QFileDialog, name, side_effect=AssertionError("a test opened a file dialog"))
                patch.start()
                self.addCleanup(patch.stop)
            made_up = base.fresh("documents")
            made_up.mkdir()
            self.documents = str(made_up)
            for module, name in ((study_exportui, "documents_folder"), (ad, "_downloads_folder")):
                patch = mock.patch.object(module, name, return_value=self.documents)
                patch.start()
                self.addCleanup(patch.stop)
            patch = mock.patch.object(study_exportui, "excel_preferred", return_value=False)
            patch.start()
            self.addCleanup(patch.stop)

        def made_up(self, name: str = "study"):
            root = base.fresh(name)
            root.mkdir()
            return base.made_up_study(str(root))

        def study(self, ini, info=None, show: bool = True, **kw):
            """A study window as the program makes it: nothing sizes it but itself. `ini` None: without a settings file."""
            info = info if info is not None else self.made_up()
            kw.setdefault("scan", base.returns(info))
            kw.setdefault("folder", info.root)
            kw.setdefault("notice", lambda viewer, sentence: None)
            kw.setdefault("choose_folder", lambda parent, start: "")
            kw.setdefault("launcher_factory", base.Factory())
            kw.setdefault("prepare", base.prepared_at_once)
            w = sw.StudyWindow(self.themes, settings_path=None if ini is None else str(ini), **kw)
            self.keep.append(w)
            if show:
                w.show()
                self.ready(w)
            return w

        def ready(self, w) -> None:
            wait(lambda: w.scanner is None, "the reading")
            if w.window_keeper is not None:
                wait(lambda: w.window_keeper.ready, "the window to settle")
            turn(20)

        def close(self, w) -> None:
            self.assertTrue(w.close())
            turn(20)

        def select(self, w, row: int) -> None:
            """As a person does it: a click on the participant."""
            item = w.list.topLevelItem(row)
            QTest.mouseClick(w.list.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                             QPoint(20, w.list.visualItemRect(item).center().y()))
            pump()
            self.assertIs(w.list.currentItem(), item)

        def compare(self, ini, table=None, show: bool = True, **kw):
            kw.setdefault("background", False)
            memory = memory_of(ini) if ini is not None else None
            w = sc.CompareWindow(tables.lively_table() if table is None else table, self.themes, ui_memory=memory, **kw)
            self.keep.append(w)
            if show:
                w.show()
                self.shown(w)
            return w

        def shown(self, w) -> None:
            pump()
            if window_keeper(w) is not None:
                wait(lambda: window_keeper(w).ready, "the window to settle")
            turn(20)

    # -------------------------------------------------------------------------------------------------------------------------- the study window
    class StudyWindowPlace(MemoryCase):
        def test_size_and_place_come_back(self):
            ini = base.fresh("place.ini")
            w = self.study(ini)
            w.setGeometry(310, 190, 1500, 900)
            self.close(w)
            w = self.study(ini)
            self.assertEqual(w.geometry().getRect(), (310, 190, 1500, 900))
            self.assertFalse(w.isMaximized())

        def test_it_is_written_a_moment_after_a_change_while_the_program_runs(self):
            ini = base.fresh("running.ini")
            w = self.study(ini)
            w.setGeometry(220, 140, 1400, 860)
            wait(lambda: (memory_of(ini).get_data("study/window") or {}).get("rect") == "220 140 1400 860", "the saving", 10)
            self.assertTrue(w.isVisible())

        def test_maximised_comes_back_maximised_with_the_normal_size_behind_it(self):
            ini = base.fresh("max.ini")
            w = self.study(ini)
            w.setGeometry(200, 120, 1300, 800)
            turn()
            w.showMaximized()
            turn()
            self.close(w)
            w = self.study(ini)
            self.assertTrue(w.isMaximized())
            self.assertEqual(memory_of(ini).get_data("study/window")["rect"], "200 120 1300 800")
            w.showNormal()
            turn()
            self.assertEqual((w.width(), w.height()), (1300, 800))

        def test_a_window_of_a_large_screen_fits_a_small_one_and_stays_remembered_for_the_large_one(self):
            ini = base.fresh("large.ini")
            w = self.study(ini)
            w.setGeometry(600, 300, 1800, 1000)
            self.close(w)
            kept = memory_of(ini).get_data("study/window")
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": SMALL}):
                w = self.study(ini)
                g = w.geometry()
                self.assertGreaterEqual(g.x(), 0)
                self.assertGreaterEqual(g.y(), 0)
                self.assertLessEqual(g.x() + g.width(), 910)
                self.assertLessEqual(g.y() + g.height(), 512)
                self.close(w)
            self.assertEqual(memory_of(ini).get_data("study/window"), kept, "a start and close on the small screen replaced nothing")
            w = self.study(ini)
            self.assertEqual(w.geometry().getRect(), (600, 300, 1800, 1000))

        def test_a_place_far_off_every_screen_comes_onto_one(self):
            ini = base.fresh("far.ini")
            memory_of(ini).put_data("study/window", {"rect": "90000 90000 1200 700", "screen": "gone"})
            w = self.study(ini)
            self.assertLessEqual(w.geometry().right(), 2560)
            self.assertLessEqual(w.geometry().bottom(), 1440)
            self.assertGreaterEqual(w.geometry().x(), 0)

        def test_the_line_between_the_list_and_the_right_side_comes_back_after_a_drag(self):
            ini = base.fresh("split.ini")
            w = self.study(ini)
            w.resize(1500, 800)
            turn()
            before = w.splitter.sizes()
            handle = w.splitter.handle(1)
            drag(handle, handle.rect().center(), 260)
            dragged = w.splitter.sizes()
            self.assertGreater(dragged[0], before[0] + 100)
            self.close(w)
            info = self.made_up()
            w = self.study(ini, info)
            self.assertEqual(w.splitter.sizes(), dragged)
            w.open_folder(info.root)                             # a new reading sets the sizes anew: the chosen ones stay
            self.ready(w)
            self.assertEqual(w.splitter.sizes(), dragged)

        def test_a_drag_just_before_the_folder_is_read_again_is_kept(self):
            ini = base.fresh("split-again.ini")
            info = self.made_up()
            w = self.study(ini, info)
            w.resize(1500, 800)
            turn()
            handle = w.splitter.handle(1)
            drag(handle, handle.rect().center(), 200)
            dragged = w.splitter.sizes()
            w._scan_finished(info)                               # at once, before the drag is written by itself
            turn(20)
            self.assertEqual(w.splitter.sizes(), dragged)
            self.assertEqual(memory_of(ini).get_data("study/split"), dragged)

        def test_the_widths_of_the_columns_come_back_after_a_drag(self):
            ini = base.fresh("columns.ini")
            w = self.study(ini)
            w.resize(1600, 800)
            turn()
            handle = w.splitter.handle(1)
            drag(handle, handle.rect().center(), 350)
            header = w.list.header()
            usual = [header.sectionSize(c) for c in range(7)]
            drag_column(header, 0, 55)
            drag_column(header, 3, 31)
            chosen = [header.sectionSize(0), header.sectionSize(3)]
            self.assertEqual(chosen, [usual[0] + 55, usual[3] + 31])
            wanted = w.list.wanted_width()
            self.close(w)
            self.assertEqual(memory_of(ini).get_data("study/columns"), {"0": chosen[0], "3": chosen[1]}, "only what the person dragged")
            info = self.made_up()
            w = self.study(ini, info)
            header = w.list.header()
            self.assertEqual([header.sectionSize(0), header.sectionSize(3)], chosen)
            self.assertEqual([header.sectionSize(c) for c in (2, 4, 5, 6)], [usual[c] for c in (2, 4, 5, 6)])
            self.assertEqual(w.list.wanted_width(), wanted, "the least width of the list is that of its words, not of the chosen widths")
            w.open_folder(info.root)
            self.ready(w)
            self.assertEqual([header.sectionSize(0), header.sectionSize(3)], chosen, "filling the list again keeps them")

        def test_no_remembered_line_makes_a_side_vanish(self):
            for i, sizes in enumerate(([100000, 0], [0, 100000], [1, 1])):
                ini = base.fresh(f"sides{i}.ini")
                memory_of(ini).put_data("study/split", sizes)
                w = self.study(ini)
                left, right = w.splitter.sizes()
                self.assertGreaterEqual(left, w.list.wanted_width(), sizes)
                self.assertGreaterEqual(right, w.splitter.widget(1).minimumSizeHint().width(), sizes)
                self.assertLessEqual(w.width(), 1280, sizes)
                self.close(w)

        def test_a_very_wide_column_does_not_widen_the_window_on_a_small_screen(self):
            ini = base.fresh("wide.ini")
            memory_of(ini).put_data("study/columns", {"0": 1600, "2": 1600})
            memory_of(ini).put_data("study/split", [90000, 90000])
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": SMALL}):
                w = self.study(ini)
                self.assertLessEqual(w.width(), 910)
                self.assertGreater(w.splitter.sizes()[1], 0)

    class StudyWindowChoices(MemoryCase):
        def test_show_whole_day_and_show_walk_come_back_from_the_buttons(self):
            ini = base.fresh("day.ini")
            w = self.study(ini)
            self.assertEqual(w.timeline.view(), P01_WALK)
            click(w.day_btn)
            self.assertEqual(w.timeline.view(), DAY_VIEW)
            self.close(w)
            w = self.study(ini)
            self.assertEqual(w.timeline.view(), DAY_VIEW)
            self.select(w, 1)
            self.assertEqual(w.timeline.view(), DAY_VIEW, "the choice holds for every participant")
            self.select(w, 0)
            click(w.walk_btn)
            self.assertEqual(w.timeline.view(), P01_WALK)
            self.select(w, 1)
            self.assertEqual(w.timeline.view(), P02_START)
            self.close(w)
            w = self.study(ini)
            self.assertIs(memory_of(ini).get_bool("study/whole_day", None), False)
            self.select(w, 0)
            self.assertEqual(w.timeline.view(), P01_WALK)

        def test_the_keys_of_the_timeline_choose_too(self):
            ini = base.fresh("keys.ini")
            w = self.study(ini)
            key(w.timeline, Qt.Key.Key_Home)
            self.close(w)
            w = self.study(ini)
            self.assertEqual(w.timeline.view(), DAY_VIEW)
            key(w.timeline, Qt.Key.Key_W)
            self.close(w)
            w = self.study(ini)
            self.assertEqual(w.timeline.view(), P01_WALK)

        def test_zoom_and_place_of_the_timeline_start_afresh(self):
            ini = base.fresh("zoom.ini")
            w = self.study(ini)
            key(w.timeline, Qt.Key.Key_Plus, Qt.Key.Key_Plus, Qt.Key.Key_Right)
            base.send_wheel(w.timeline, w.timeline.width() / 2, 40, dy=240)
            self.assertNotEqual(w.timeline.view(), P01_WALK)
            self.close(w)
            self.assertNotIn("ui/study/whole_day", kept_names(ini))
            w = self.study(ini)
            self.assertEqual(w.timeline.view(), P01_WALK)

        def test_the_folder_chooser_of_a_first_study_starts_where_it_was_used_last(self):
            ini, chosen = base.fresh("first-study.ini"), base.fresh("not a study")
            chosen.mkdir()
            asked: list = []
            refuse = base.raises(sw.StudyError("a made-up refusal"))
            for answer in (str(chosen), ""):
                w = self.study(ini, scan=refuse, folder=None,
                               choose_folder=lambda parent, start, answer=answer: asked.append(start) or answer)
                click(w.open_btn)
                self.ready(w)
                self.close(w)
            self.assertEqual(asked, ["", str(chosen)])
            self.assertIsNone(settings_of(ini).value("study/folder"), "a folder that could not be read is not opened at the next start")

        def test_the_selected_participant_comes_back_for_the_same_folder_only(self):
            ini = base.fresh("selected.ini")
            first, other = self.made_up("first"), self.made_up("other")
            w = self.study(ini, first)
            self.select(w, 1)
            self.close(w)
            w = self.study(ini, first)
            self.assertEqual(w.current_participant().pid, "P02")
            self.assertEqual(w.title.text()[:3], "P02")
            self.close(w)
            w = self.study(ini, other)
            self.assertEqual(w.current_participant().pid, "P01", "another folder: nothing is remembered for it")
            self.close(w)
            w = self.study(ini, first)
            self.assertEqual(w.current_participant().pid, "P02", "looking at another folder replaced nothing")
            key(w.list, Qt.Key.Key_Down)
            self.assertEqual(w.current_participant().pid, "P03")
            self.close(w)
            w = self.study(ini, first)
            self.assertEqual((w.current_participant().pid, w.current_participant().day), ("P03", WINTER))

        def test_the_folder_written_in_another_way_is_the_same_folder(self):
            ini = base.fresh("same-folder.ini")
            info = self.made_up()
            memory_of(ini).put_data("study/selected", {"folder": info.root.upper() + os.sep, "pid": "P02", "day": SUMMER})
            w = self.study(ini, info)
            self.assertEqual(w.current_participant().pid, "P02" if os.name == "nt" else "P01")

        def test_a_remembered_participant_that_is_gone_is_not_replaced_by_the_one_shown_instead(self):
            ini = base.fresh("gone.ini")
            info = self.made_up()
            w = self.study(ini, info)
            self.select(w, 2)
            self.close(w)
            kept = memory_of(ini).get_data("study/selected")
            fewer = base.made_up_study(info.root)
            fewer.participants = fewer.participants[:2]
            w = self.study(ini, fewer)
            self.assertEqual(w.current_participant().pid, "P01")
            self.close(w)
            self.assertEqual(memory_of(ini).get_data("study/selected"), kept)
            w = self.study(ini, info)
            self.assertEqual(w.current_participant().pid, "P03", "back again, so selected again")

        def test_another_day_of_the_same_number_is_not_taken_for_it(self):
            ini = base.fresh("day-of.ini")
            info = self.made_up()
            memory_of(ini).put_data("study/selected", {"folder": info.root, "pid": "P03", "day": SUMMER})
            w = self.study(ini, info)
            self.assertEqual(w.current_participant().pid, "P01")

        def test_the_participant_selected_after_adding_files_is_the_remembered_one(self):
            ini = base.fresh("added.ini")
            info = self.made_up()
            w = self.study(ini, info, add_dialog=FakeAdd)
            self.assertTrue(w.add_data())
            dialog = w.add_dialog
            dialog.adding.emit()
            dialog.added.emit(sa.Report([sa.Added(0, "made up", "gps", SUMMER, "P02", ["file"])], [], False, 0, False))
            dialog.accept()
            self.ready(w)
            self.assertEqual(w.current_participant().pid, "P02")
            self.close(w)
            w = self.study(ini, info)
            self.assertEqual(w.current_participant().pid, "P02")

        def test_a_start_and_a_close_without_a_change_write_nothing_of_the_new_kind(self):
            ini = base.fresh("untouched.ini")
            info = self.made_up()
            w = self.study(ini, info)
            turn(800)                                            # longer than the program waits before it writes
            self.assertEqual(kept_names(ini), [])
            self.close(w)
            self.assertEqual(kept_names(ini), [])
            self.assertEqual(settings_of(ini).value("study/folder"), os.path.abspath(info.root), "as before")

        def test_a_minimised_window_keeps_the_place_it_had(self):
            ini = base.fresh("minimised.ini")
            w = self.study(ini)
            w.setGeometry(260, 150, 1350, 820)
            turn()
            w.showMinimized()
            turn()
            self.close(w)
            w = self.study(ini)
            self.assertEqual((w.geometry().getRect(), w.isMinimized()), ((260, 150, 1350, 820), False))

        def test_a_window_closed_before_it_has_settled_writes_nothing(self):
            ini = base.fresh("early.ini")
            memory_of(ini).put_data("study/window", {"rect": "300 200 1500 900", "screen": "virtual"})
            kept = memory_of(ini).get_data("study/window")
            w = self.study(ini, show=False)
            w.show()
            w.close()
            turn(800)
            self.assertEqual(memory_of(ini).get_data("study/window"), kept)

        def test_without_a_settings_file_nothing_is_stored_and_the_choices_work(self):
            before = sorted(os.listdir(base.STATE["dir"]))
            info = self.made_up()
            made = [p for p in sorted(os.listdir(base.STATE["dir"])) if p not in before]
            w = self.study(None, info, choose_style=lambda parent, excel: "excel", choose_save=lambda parent, start: "")
            self.assertEqual((w.ui_memory.stores, w.window_keeper, w.split_keeper, w.list.keeper), (False, None, None, None))
            self.assertEqual(keepers_of(w, (ui_memory.WindowKeeper, ui_memory.SplitterKeeper, ui_memory.ColumnKeeper)), [])
            w.resize(1400, 800)
            click(w.day_btn)
            self.select(w, 1)
            self.assertEqual(w.timeline.view(), DAY_VIEW)
            self.assertFalse(w.export_table())
            self.close(w)
            self.assertEqual([p for p in sorted(os.listdir(base.STATE["dir"])) if p not in before], made, "no file was made")
            w = self.study(None, info)
            self.assertEqual((w.current_participant().pid, w.timeline.view()), ("P01", P01_WALK))

        def test_damaged_values_are_ignored(self):
            names = ("study/window", "study/split", "study/columns", "study/whole_day", "study/selected", "export/kind", "folders/export")
            info = self.made_up()
            plain = self.study(None, info)
            usual = (plain.geometry().getRect(), [plain.list.header().sectionSize(c) for c in (0, 2, 3, 4, 5, 6)], plain.timeline.view())
            self.close(plain)
            for i, junk in enumerate(JUNK):
                ini = base.fresh(f"junk{i}.ini")
                write_ini(ini, {f"ui/{name}": junk for name in names})
                seen = []
                w = self.study(ini, info, choose_style=lambda parent, excel: seen.append(excel) or "standard",
                               choose_save=lambda parent, start: seen.append(start) or "")
                expected = DAY_VIEW if junk == "true" else usual[2]          # "true" is a good value of the one yes-or-no entry
                self.assertEqual((w.geometry().getRect(), w.current_participant().pid, w.timeline.view()), (usual[0], "P01", expected), junk[:30])
                self.assertEqual([w.list.header().sectionSize(c) for c in (0, 2, 3, 4, 5, 6)], usual[1], junk[:30])
                self.assertGreater(min(w.splitter.sizes()), 0, junk[:30])
                self.assertFalse(w.export_table())
                self.assertEqual(seen[0], False, junk[:30])
                if not os.path.isabs(junk):
                    self.assertEqual(os.path.dirname(seen[1]), self.documents, junk[:30])
                self.close(w)

        def test_a_settings_file_that_cannot_be_written_costs_only_the_memory(self):
            ini = base.fresh("readonly.ini")
            w = self.study(ini)
            self.select(w, 1)
            self.close(w)
            os.chmod(ini, stat.S_IREAD)
            self.addCleanup(os.chmod, ini, stat.S_IREAD | stat.S_IWRITE)
            before = ini.read_bytes()
            info = self.made_up()
            w = self.study(ini, info, choose_style=lambda parent, excel: "excel", choose_save=lambda parent, start: "")
            w.setGeometry(100, 100, 1200, 700)
            self.select(w, 2)
            click(w.day_btn)
            handle = w.splitter.handle(1)
            drag(handle, handle.rect().center(), 90)
            drag_column(w.list.header(), 0, 30)
            self.assertFalse(w.export_table())
            turn(800)
            self.close(w)
            self.assertEqual(ini.read_bytes(), before)

    class TheExport(MemoryCase):
        def asked(self, ini, info, style, path):
            self.questions: list = []

            def choose_style(parent, excel):
                self.questions.append(excel)
                return style

            def choose_save(parent, start):
                self.questions.append(start)
                return path
            return self.study(ini, info, choose_style=choose_style, choose_save=choose_save, export=lambda *_a, **_k: ("a.csv", "a_notes.txt"))

        def export(self, w) -> bool:
            started = w.export_table()
            self.settle(w)
            return started

        def test_the_kind_and_the_folder_of_the_save_dialog_come_back(self):
            ini, out = base.fresh("export.ini"), base.fresh("tables")
            out.mkdir()
            info = self.made_up()
            name = os.path.basename(info.root) + " per minute.csv"
            w = self.asked(ini, info, "excel", str(out / "table.csv"))
            self.assertTrue(self.export(w))
            self.assertEqual(self.questions, [False, os.path.join(self.documents, name)])
            self.close(w)
            w = self.asked(ini, info, "standard", str(out / "table.csv"))
            self.assertTrue(self.export(w))
            self.assertEqual(self.questions, [True, os.path.join(str(out), name)])
            self.close(w)
            w = self.asked(ini, info, None, "")
            self.assertFalse(self.export(w))
            self.assertEqual(self.questions, [False])

        def test_a_closed_question_keeps_nothing_that_was_not_chosen(self):
            ini = base.fresh("closed.ini")
            info = self.made_up()
            w = self.asked(ini, info, None, "")
            self.export(w)
            self.assertEqual(kept_names(ini), [], "the first question was closed")
            self.close(w)
            w = self.asked(ini, info, "excel", "")
            self.export(w)
            self.assertEqual(kept_names(ini), ["ui/export/kind"], "the kind was chosen, no folder was")

        def test_the_dialog_itself_keeps_its_size(self):
            ini = base.fresh("export-size.ini")
            sizes = []

            def answer(resize, button):
                d = next((x for x in self.app.topLevelWidgets() if isinstance(x, study_exportui.ExportDialog) and x.isVisible()), None)
                if d is None or window_keeper(d) is None or not window_keeper(d).ready:
                    QTimer.singleShot(10, lambda: answer(resize, button))
                    return
                sizes.append((d.width(), d.height()))
                if resize:
                    d.resize(*resize)
                getattr(d, button).click()
            w = self.study(ini, choose_save=lambda parent, start: "")
            QTimer.singleShot(0, lambda: answer((640, 330), "cancel_btn"))
            self.assertFalse(w.export_table())                 # the real dialog of the program, asked by the window
            QTimer.singleShot(0, lambda: answer(None, "cancel_btn"))
            self.assertFalse(w.export_table())
            self.assertNotEqual(sizes[0], (640, 330))
            self.assertEqual(sizes[1], (640, 330))
            self.assertNotIn("ui/export/kind", kept_names(ini))

    # -------------------------------------------------------------------------------------------------------------------------- "Fix time"
    class FixTime(MemoryCase):
        def fixing(self, ini, info=None):
            info = info if info is not None else self.made_up()
            for source in ('gps', 'wrist'):                       # a device is only offered when files of it were read
                info.participants[0].sources[source].files = ['a made-up file']
            made = []

            def make(info_, participant, parent):
                made.append(study_fix.FixTimeDialog(info_, participant, parent, scan=base.returns(info_), confirm=lambda *_a: False,
                                                    debounce_ms=100000))
                return made[-1]
            w = self.study(ini, info, fix_dialog=make)
            return w, made

        def opened(self, w, made):
            self.assertTrue(w.fix_time(), w.message.text())
            d = made[-1]
            pump()
            if window_keeper(d) is not None:
                wait(lambda: window_keeper(d).ready, "the dialog to settle")
            return d

        def test_the_size_comes_back_and_what_was_typed_and_not_saved_does_not(self):
            ini = base.fresh("fix.ini")
            w, made = self.fixing(ini)
            d = self.opened(w, made)
            usual = (d.width(), d.height())
            d.resize(950, 610)
            QTest.keyClicks(d.reason_edit, "made-up reason")
            click(d.earlier_btn)
            key(d.hours, Qt.Key.Key_Up, Qt.Key.Key_Up)
            self.assertEqual((d.hours.value(), d.reason_edit.text()), (2, "made-up reason"))
            click(d.close_btn)
            self.assertIsNone(w.fix_dialog)
            self.assertEqual(kept_names(ini), ["ui/dialogs/fix"], "only the size")
            d = self.opened(w, made)
            self.assertEqual((d.width(), d.height()), (950, 610))
            self.assertNotEqual(usual, (950, 610))
            self.assertEqual((d.hours.value(), d.reason_edit.text(), d.later_btn.isChecked()), (0, "", True))
            d.reject()
            self.close(w)
            w, made = self.fixing(ini)
            self.assertEqual((self.opened(w, made).width(), made[-1].height()), (950, 610))

        def test_closing_the_study_window_keeps_the_size_of_the_open_dialog(self):
            ini = base.fresh("fix-closing.ini")
            w, made = self.fixing(ini)
            self.opened(w, made).resize(990, 630)
            self.close(w)
            self.assertEqual(memory_of(ini).get_data("dialogs/fix"), {"size": [990, 630]})

        def test_a_size_of_a_large_screen_is_cut_on_a_small_one_and_kept(self):
            ini = base.fresh("fix-small.ini")
            memory_of(ini).put_data("dialogs/fix", {"size": [2000, 1200]})
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": SMALL}):
                w, made = self.fixing(ini)
                d = self.opened(w, made)
                self.assertLessEqual(d.width(), 910)
                self.assertLessEqual(d.height(), 512)
                d.reject()
            self.assertEqual(memory_of(ini).get_data("dialogs/fix"), {"size": [2000, 1200]})

        def test_damaged_sizes_and_no_settings_file_give_the_usual_dialog(self):
            w, made = self.fixing(None)
            d = self.opened(w, made)
            usual = (d.width(), d.height())
            self.assertIsNone(window_keeper(d))
            d.reject()
            for i, junk in enumerate(JUNK):
                ini = base.fresh(f"fix-junk{i}.ini")
                write_ini(ini, {"ui/dialogs/fix": junk})
                w, made = self.fixing(ini)
                d = self.opened(w, made)
                self.assertEqual((d.width(), d.height()), usual, junk[:30])
                d.reject()
                self.close(w)

    # -------------------------------------------------------------------------------------------------------------------------- "Add data"
    class AddData(MemoryCase):
        def adding(self, ini, info=None, files=(), folder=""):
            info = info if info is not None else self.made_up()
            self.starts: list = []
            made = []

            def choose_files(parent, start):
                self.starts.append(("files", start))
                return [str(p) for p in files]

            def choose_folder(parent, start):
                self.starts.append(("folder", start))
                return str(folder) if folder else ""

            def make(folder_, info_, parent, paths):
                made.append(ad.AddDataDialog(folder_, info_, parent, paths, choose_files=choose_files, choose_folder=choose_folder,
                                             recognise=lambda *_a, **_k: [], plan=lambda *_a, **_k: []))
                return made[-1]
            w = self.study(ini, info, add_dialog=make)
            return w, made

        def opened(self, w, made):
            self.assertTrue(w.add_data(), w.message.text())
            d = made[-1]
            pump()
            if window_keeper(d) is not None:
                wait(lambda: window_keeper(d).ready, "the dialog to settle")
            return d

        def downloads(self):
            folder = base.fresh("downloads")
            (folder / "walks" / "new").mkdir(parents=True)
            (folder / "walks" / "a.gpx").write_bytes(b"made up")
            return folder

        def test_the_folders_of_the_two_choosers_come_back(self):
            ini, made_up = base.fresh("add.ini"), self.downloads()
            w, made = self.adding(ini, files=[made_up / "walks" / "a.gpx"], folder=made_up / "walks" / "new")
            d = self.opened(w, made)
            self.assertEqual((d.files_folder, d.folder_folder), ("", ""))
            click(d.files_btn)
            wait(lambda: not d.busy, "the dialog")
            click(d.folder_btn)
            wait(lambda: not d.busy, "the dialog")
            self.assertEqual(self.starts, [("files", self.documents), ("folder", self.documents)])
            d.reject()
            self.close(w)
            w, made = self.adding(ini)
            d = self.opened(w, made)
            walks = str(made_up / "walks")
            self.assertEqual((d.files_folder, d.folder_folder), (walks, walks), "the same as before the program ended")
            click(d.files_btn)
            click(d.folder_btn)
            self.assertEqual(self.starts, [("files", walks), ("folder", walks)])
            d.reject()

        def test_a_folder_on_a_network_and_a_closed_chooser_are_not_remembered(self):
            ini = base.fresh("add-net.ini")
            w, made = self.adding(ini)
            d = self.opened(w, made)
            click(d.files_btn)
            click(d.folder_btn)
            self.assertEqual(kept_names(ini), [])
            d._choose_folder = lambda parent, start: "\\\\no-such-server.invalid\\share\\new"
            with mock.patch.object(d, "add_paths", return_value=True):
                click(d.folder_btn)
            self.assertNotIn("ui/folders/add_folder", kept_names(ini))
            d.reject()

        def test_the_size_and_the_column_widths_come_back(self):
            ini, made_up = base.fresh("add-size.ini"), self.downloads()
            w, made = self.adding(ini, folder=made_up / "walks")
            d = self.opened(w, made)
            usual = [d.table.columnWidth(c) for c in range(7)]
            d.resize(1300, 760)
            click(d.folder_btn)
            wait(lambda: not d.busy, "the dialog")
            d.stack.setCurrentWidget(d.table)                    # the table is shown once files were found; the stand-in finds none
            turn()
            header = d.table.horizontalHeader()
            drag_column(header, ad.COL_WHAT, 60)
            drag_column(header, ad.COL_PERSON, 24)
            chosen = {str(c): d.table.columnWidth(c) for c in (ad.COL_WHAT, ad.COL_PERSON)}
            self.assertEqual(chosen, {"1": usual[1] + 60, "4": usual[4] + 24})
            d.reject()
            self.close(w)
            self.assertEqual(memory_of(ini).get_data("dialogs/add_columns"), chosen)
            w, made = self.adding(ini)
            d = self.opened(w, made)
            self.assertEqual((d.width(), d.height()), (1300, 760))
            self.assertEqual([d.table.columnWidth(c) for c in (0, 1, 3, 4, 5, 6)],
                             [usual[0], chosen["1"], usual[3], chosen["4"], usual[5], usual[6]])
            d.reject()

        def test_a_size_of_a_large_screen_is_cut_on_a_small_one(self):
            ini = base.fresh("add-small.ini")
            memory_of(ini).put_data("dialogs/add", {"size": [2000, 1200]})
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": SMALL}):
                w, made = self.adding(ini)
                d = self.opened(w, made)
                self.assertLessEqual(d.width(), 910)
                self.assertLessEqual(d.height(), 512)
                d.reject()
            self.assertEqual(memory_of(ini).get_data("dialogs/add"), {"size": [2000, 1200]})

        def test_damaged_values_and_no_settings_file_give_the_usual_dialog(self):
            made_up = self.downloads()
            w, made = self.adding(None, folder=made_up / "walks")
            d = self.opened(w, made)
            usual = ((d.width(), d.height()), [d.table.columnWidth(c) for c in (0, 1, 3, 4, 5, 6)])
            self.assertEqual(keepers_of(d, (ui_memory.WindowKeeper, ui_memory.ColumnKeeper)), [])
            click(d.folder_btn)
            self.assertEqual(d.folder_folder, str(made_up), "remembered while the dialog is open, as before")
            d.reject()
            for i, junk in enumerate(JUNK):
                ini = base.fresh(f"add-junk{i}.ini")
                write_ini(ini, {f"ui/{name}": junk for name in ("dialogs/add", "dialogs/add_columns", "folders/add_files", "folders/add_folder")})
                w, made = self.adding(ini)
                d = self.opened(w, made)
                self.assertEqual(((d.width(), d.height()), [d.table.columnWidth(c) for c in (0, 1, 3, 4, 5, 6)]), usual, junk[:30])
                if not os.path.isabs(junk):
                    self.assertEqual((d.files_folder, d.folder_folder), ("", ""), junk[:30])
                d.reject()
                self.close(w)

    # -------------------------------------------------------------------------------------------------------------------------- "Compare values"
    class Compare(MemoryCase):
        def tab(self, w, index: int) -> None:
            QTest.mouseClick(w.tabs, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, w.tabs.tabRect(index).center())
            pump()
            self.assertEqual(w.tabs.currentIndex(), index)

        def tick(self, w, column: str) -> None:
            """Space on the value in the list beside the overview."""
            item = w.value_items()[column]
            w.chooser.setCurrentItem(item)
            key(w.chooser, Qt.Key.Key_Space)

        def choose(self, box, steps: int = 1) -> None:
            """Choose the entry `steps` further down in a box, with the arrow keys."""
            before = box.currentIndex()
            key(box, *[Qt.Key.Key_Down if steps > 0 else Qt.Key.Key_Up] * abs(steps))
            self.assertNotEqual(box.currentIndex(), before)

        def seen(self, w) -> dict:
            return {"tab": w.tabs.currentIndex(), "pair": w.pair(), "values": w.overview_values(), "together": w.together_btn.isChecked(),
                    "highlight": w.highlight_box.currentData(), "person": w.person_box.currentData(), "kind": w.kind_box.currentData(),
                    "sort": w.model.sorted_by, "folded": sorted(w.chooser.topLevelItem(i).text(0) for i in range(w.chooser.topLevelItemCount())
                                                                if not w.chooser.topLevelItem(i).isExpanded())}

        def change_everything(self, w) -> dict:
            first = w.seen_first = self.seen(w)
            self.tick(w, w.overview_values()[0])
            group = w.chooser.topLevelItem(0)
            w.chooser.setCurrentItem(group)
            key(w.chooser, Qt.Key.Key_Left)
            self.assertFalse(group.isExpanded())
            self.tab(w, sc.TWO_VALUES)
            self.choose(w.a_box, 2)
            self.choose(w.b_box, 2)
            click(w.together_btn)
            self.choose(w.highlight_box, 3)
            self.tab(w, sc.OVER_TIME)
            self.choose(w.person_box, 2)
            self.tab(w, sc.TABLE)
            self.choose(w.kind_box, -1)
            header = w.view.horizontalHeader()
            click_section(header, 2)
            click_section(header, 2)
            now = self.seen(w)
            for name in first:
                self.assertNotEqual(now[name], first[name], name)
            return now

        def test_everything_chosen_comes_back(self):
            ini = base.fresh("compare.ini")
            with mock.patch.object(study_exportui, "excel_preferred", return_value=False):
                w = self.compare(ini)
                self.assertEqual(self.seen(w)["kind"], "standard")
                chosen = self.change_everything(w)
                self.assertEqual((chosen["kind"], chosen["together"], chosen["highlight"], chosen["person"]), ("excel", True, "P03", "P03"))
                self.assertEqual(chosen["sort"], (2, Qt.SortOrder.DescendingOrder))
                self.close(w)
                again = self.compare(ini)
            self.assertEqual(self.seen(again), chosen)
            self.assertEqual(again.pages.currentIndex(), sc.TABLE)
            self.assertTrue(again.pair_bar.isVisible())
            header = again.view.horizontalHeader()
            self.assertEqual((header.sortIndicatorSection(), header.sortIndicatorOrder()), (2, Qt.SortOrder.DescendingOrder))
            values = [r.first for r in again.model.rows]
            self.assertEqual(values, sorted(values, reverse=True))
            self.tab(again, sc.TWO_VALUES)
            self.assertIs(again.two_stack.currentWidget(), again.cloud)
            self.assertTrue(again.highlight_box.isVisible())

        def test_each_participant_comes_back_after_all_together(self):
            ini = base.fresh("each.ini")
            w = self.compare(ini)
            self.tab(w, sc.TWO_VALUES)
            click(w.together_btn)
            self.close(w)
            w = self.compare(ini)
            self.assertTrue(w.together_btn.isChecked())
            click(w.each_btn)
            self.close(w)
            w = self.compare(ini)
            self.assertTrue(w.each_btn.isChecked())
            self.assertIs(w.two_stack.currentWidget(), w.grid)

        def test_nobody_highlighted_comes_back(self):
            ini = base.fresh("nobody.ini")
            w = self.compare(ini)
            self.tab(w, sc.TWO_VALUES)
            click(w.together_btn)
            self.choose(w.highlight_box, 2)
            self.choose(w.highlight_box, -2)
            self.close(w)
            self.assertIsNone(self.compare(ini).highlight_box.currentData())

        def test_swap_and_a_click_in_the_overview_are_choices_of_the_pair_too(self):
            ini = base.fresh("swap.ini")
            w = self.compare(ini)
            self.tab(w, sc.TWO_VALUES)
            first = w.pair()
            click(w.swap_btn)
            self.close(w)
            w = self.compare(ini)
            self.assertEqual(w.pair(), (first[1], first[0]))
            self.tab(w, sc.OVERVIEW)
            columns = w.overview_values()
            w.matrix.cellClicked.emit(columns[2], columns[3])    # what a click on a cell of the picture says
            pump()
            self.close(w)
            w = self.compare(ini)
            self.assertEqual((w.pair(), w.tabs.currentIndex()), ((columns[2], columns[3]), sc.TWO_VALUES))

        def test_the_filters_start_at_their_defaults(self):
            ini = base.fresh("filters.ini")
            w = self.compare(ini)
            w.people_actions["P02"].trigger()
            click(w.walk_box)
            click(w.warmup_box)
            key(w.lag_box, Qt.Key.Key_Up, Qt.Key.Key_Up)
            w.lag_box.interpretText()
            pump()
            self.assertEqual((w.chosen_participants(), w.walk_box.isChecked(), w.warmup_box.isChecked(), w.lag_min()),
                             (["P01", "P03", "P04", "P05"], False, True, 2))
            self.tab(w, sc.TWO_VALUES)
            self.close(w)
            self.assertEqual(kept_names(ini), ["ui/compare/tab", "ui/compare/window"] if "ui/compare/window" in kept_names(ini)
                             else ["ui/compare/tab"], "no filter is in the file")
            w = self.compare(ini)
            self.assertEqual((w.chosen_participants(), w.walk_box.isChecked(), w.warmup_box.isChecked(), w.lag_min()),
                             (["P01", "P02", "P03", "P04", "P05"], True, False, 0))
            self.assertEqual(w.people_btn.text(), "Participants: all 5")

        def test_a_participant_left_out_does_not_replace_the_highlighted_one(self):
            ini = base.fresh("left-out.ini")
            w = self.compare(ini)
            self.tab(w, sc.TWO_VALUES)
            click(w.together_btn)
            self.choose(w.highlight_box, 2)
            w.people_actions["P02"].trigger()
            pump()
            self.assertIsNone(w.highlight_box.currentData())
            self.close(w)
            self.assertEqual(self.compare(ini).highlight_box.currentData(), "P02")

        def test_the_empty_window_of_the_study_window_gives_its_first_table_the_choices(self):
            ini = base.fresh("empty-first.ini")
            w = self.compare(ini)
            chosen = self.change_everything(w)
            self.close(w)
            w = sc.CompareWindow(StudyTable(), self.themes, background=False, ui_memory=memory_of(ini))
            self.keep.append(w)
            w.set_table(tables.lively_table())
            w.show()
            self.shown(w)
            self.assertEqual(self.seen(w), chosen)

        def test_a_new_table_keeps_what_is_chosen_now_not_what_another_window_chose_since(self):
            ini = base.fresh("two-windows.ini")
            first = self.compare(ini)
            self.tab(first, sc.TWO_VALUES)
            mine = first.pair()
            second = self.compare(ini)
            self.choose(second.a_box, 3)
            first.set_table(tables.lively_table(people=4))
            pump()
            self.assertEqual(first.pair(), mine)

        def test_ticks_of_measurements_that_a_table_lacks_are_kept_for_a_later_one(self):
            ini = base.fresh("lacking.ini")
            names = ("gps_speed_ms", "emp_hr_clean", "emp_steps", "atmo_temp_c")
            w = self.compare(ini, tables.lively_table(names=names))
            self.tick(w, "emp_steps")
            full = w.overview_values()
            self.assertEqual(sorted(full), ["atmo_temp_c", "emp_hr_clean", "gps_speed_ms"])
            self.close(w)
            smaller = tables.lively_table(names=names[:3])
            w = self.compare(ini, smaller)
            self.assertEqual(sorted(w.overview_values()), ["emp_hr_clean", "gps_speed_ms"])
            self.tick(w, "emp_steps")
            self.close(w)
            w = self.compare(ini, tables.lively_table(names=names))
            self.assertEqual(sorted(w.overview_values()), sorted(names))

        def test_a_table_that_has_fewer_than_two_of_the_ticked_values_shows_the_usual_ones(self):
            ini = base.fresh("few.ini")
            memory_of(ini).put_data("compare/overview", ["atmo_pm1", "ref_cglo_wm2", "gps_speed_ms"])
            usual = self.compare(None).overview_values()
            self.assertEqual(self.compare(ini).overview_values(), usual)
            self.assertEqual(memory_of(ini).get_data("compare/overview"), ["atmo_pm1", "ref_cglo_wm2", "gps_speed_ms"], "and the choice is kept")

        def test_untick_all_and_usual_values_come_back_as_they_are(self):
            ini = base.fresh("untick.ini")
            w = self.compare(ini)
            usual = w.overview_values()
            click(w.none_btn)
            self.close(w)
            w = self.compare(ini)
            self.assertEqual(w.overview_values(), [])
            self.assertEqual(w.matrix_sentence.text(), sc.TOO_FEW_VALUES)
            click(w.usual_btn)
            self.assertEqual(w.overview_values(), usual)
            self.close(w)
            self.assertNotIn("ui/compare/overview", kept_names(ini))
            self.assertEqual(self.compare(ini).overview_values(), usual)

        def test_the_size_and_place_and_the_column_widths_come_back(self):
            ini = base.fresh("compare-size.ini")
            w = self.compare(ini)
            w.setGeometry(280, 160, 1450, 920)
            self.tab(w, sc.TABLE)
            header = w.view.horizontalHeader()
            usual = header.sectionSize(1)
            drag_column(header, 1, 70)
            self.assertEqual(header.sectionSize(1), usual + 70)
            self.choose(w.a_box)                                  # the table is made again: the chosen width stays
            self.assertEqual(header.sectionSize(1), usual + 70)
            self.close(w)
            w = self.compare(ini)
            self.assertEqual(w.geometry().getRect(), (280, 160, 1450, 920))
            self.assertEqual((w.view.horizontalHeader().sectionSize(1), w.view.horizontalHeader().sectionSize(0)), (usual + 70, usual))

        def test_maximised_and_a_large_window_on_a_small_screen(self):
            ini = base.fresh("compare-small.ini")
            w = self.compare(ini)
            w.setGeometry(500, 300, 1800, 1000)
            turn()
            self.close(w)
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": SMALL}):
                w = self.compare(ini)
                self.assertLessEqual(w.geometry().right(), 910)
                self.assertLessEqual(w.geometry().bottom(), 512)
                self.close(w)
            w = self.compare(ini)
            self.assertEqual(w.geometry().getRect(), (500, 300, 1800, 1000))
            w.showMaximized()
            turn()
            self.close(w)
            self.assertTrue(self.compare(ini).isMaximized())

        def test_the_folder_of_save_as_csv_comes_back(self):
            ini, root, out = base.fresh("csv.ini"), base.fresh("csv study"), base.fresh("csv out")
            out.mkdir()
            info, asked = tables.made_up_info(root), []

            def choose(parent, start):
                asked.append(start)
                return str(out / "pairs.csv") if len(asked) == 1 else ""
            w = self.compare(ini, info=info, choose_save=choose)
            self.tab(w, sc.TABLE)
            click(w.save_btn)
            self.assertTrue((out / "pairs.csv").is_file(), w.message.text())
            self.close(w)
            w = self.compare(ini, info=info, choose_save=choose)
            click(w.save_btn)
            self.assertEqual([os.path.dirname(s) for s in asked], [self.documents, str(out)])

        def test_a_start_writes_nothing_and_without_a_settings_file_nothing_is_stored(self):
            ini = base.fresh("compare-untouched.ini")
            w = self.compare(ini)
            turn(800)
            self.assertEqual(kept_names(ini), [])
            self.close(w)
            self.assertEqual(kept_names(ini), [])
            before = sorted(os.listdir(base.STATE["dir"]))
            w = self.compare(None)
            self.assertEqual(keepers_of(w, (ui_memory.WindowKeeper, ui_memory.ColumnKeeper)), [])
            usual = self.seen(w)
            self.change_everything(w)
            self.close(w)
            self.assertEqual(sorted(os.listdir(base.STATE["dir"])), before)
            self.assertEqual(self.seen(self.compare(None)), usual)

        def test_damaged_values_are_ignored(self):
            names = ("window", "tab", "pair", "overview", "together", "highlight", "person", "kind", "sort", "columns", "closed_groups")
            plain = self.compare(None)
            usual = (self.seen(plain), plain.geometry().getRect())
            for i, junk in enumerate(JUNK + ("{\"v\": 1, \"d\": [9, 7]}", "{\"v\": 1, \"d\": [\"nothing\", \"gps_speed_ms\"]}", "99", "-1")):
                ini = base.fresh(f"compare-junk{i}.ini")
                write_ini(ini, {f"ui/compare/{name}": junk for name in names} | {"ui/folders/compare_csv": junk})
                w = self.compare(ini)
                now = self.seen(w)
                expected = dict(usual[0])
                if junk == "true":
                    expected["together"] = True
                if junk == "1":
                    expected["tab"] = 1
                if junk == "{\"v\": 1, \"d\": []}":
                    expected["values"] = []                      # a good value of the ticked values: "everything unticked"
                self.assertEqual((now, w.geometry().getRect()), (expected, usual[1]), junk[:40])
                for tab in (sc.TWO_VALUES, sc.OVER_TIME, sc.TABLE, sc.OVERVIEW):
                    self.tab(w, tab)
                self.close(w)

        def test_a_settings_file_that_cannot_be_written_costs_only_the_memory(self):
            ini = base.fresh("compare-readonly.ini")
            memory_of(ini).put("compare/tab", 1)
            os.chmod(ini, stat.S_IREAD)
            self.addCleanup(os.chmod, ini, stat.S_IREAD | stat.S_IWRITE)
            before = ini.read_bytes()
            w = self.compare(ini)
            self.assertEqual(w.tabs.currentIndex(), 1)
            self.tab(w, sc.OVERVIEW)
            self.change_everything(w)
            w.setGeometry(100, 100, 1000, 700)
            turn(800)
            self.close(w)
            self.assertEqual(ini.read_bytes(), before)

    # -------------------------------------------------------------------------------------------------------------------------- through the study window
    class ThroughTheStudyWindow(MemoryCase):
        def comparing(self, ini, info):
            def compare(info_, progress=None, cancelled=None):
                return study_jobs.Comparison(tables.lively_table(), {}, "a made-up stamp")
            w = self.study(ini, info, compare=compare)
            self.assertTrue(w.compare_values(), w.message.text())
            self.settle(w)
            view = w.comparison
            self.assertIsNotNone(view, w.message.text())
            self.shown(view)
            return w, view

        def test_the_compare_window_of_the_next_start_is_as_it_was_left(self):
            ini = base.fresh("through.ini")
            info = self.made_up()
            w, view = self.comparing(ini, info)
            self.assertTrue(view.ui_memory.stores)
            view.setGeometry(240, 150, 1380, 880)
            QTest.mouseClick(view.tabs, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, view.tabs.tabRect(sc.TWO_VALUES).center())
            pump()
            click(view.together_btn)
            self.close(w)                                         # closes the comparison too
            self.assertIsNone(w.comparison)
            w, view = self.comparing(ini, info)
            self.assertEqual((view.geometry().getRect(), view.tabs.currentIndex(), view.together_btn.isChecked()),
                             ((240, 150, 1380, 880), sc.TWO_VALUES, True))

        def test_a_settings_file_of_the_program_before_keeps_its_entries(self):
            ini = base.fresh("today.ini")
            info = self.made_up()
            before = {"study/folder": os.path.abspath(info.root), "appearance/theme": "dark", "layout/choice": "standard", "map/street_map": "true",
                      "marks/presets": "[\"Car\"]", "window/rect": "100 80 1300 1000"}
            write_ini(ini, before)
            w = self.study(ini, info, folder=None)
            self.assertEqual(w.info, info, "the study folder of the file is opened, as before")
            click(w.day_btn)
            self.select(w, 1)
            w.setGeometry(100, 100, 1200, 700)
            self.close(w)
            for name, value in before.items():
                self.assertEqual(str(settings_of(ini).value(name)), value, name)


if __name__ == "__main__":
    unittest.main()
