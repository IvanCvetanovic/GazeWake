"""Tests of the "Time zones" dialog and of its place in the study window (gazewake_qt/study_zonedialog.py, study_window.py) and of what in the desktop app follows the
zones that it saves (the timeline, the viewer, the "Add data" and "Fix time" dialogs, "Compare values"). The writer and the files are in
tests/test_study_timezone_settings.py.

Everything is made up while the tests run: studies are written into temporary folders (the days lie in 2031: 4 March is winter time, one hour ahead of UTC in Vienna), every
window gets an explicit settings file there (or none), GAZEWAKE_HOME points there too, and no file dialog is ever opened. Qt runs on the offscreen platform only; keys and
mouse clicks are made here and handed to widgets of this process. Waits are on a condition with a limit.

Run:   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_study_timezone_dialog.py        (without PySide6 only the check of the files runs)
"""
import dataclasses
import gc
import html
import json
import os
import re
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_study_window as base  # noqa: E402  (sets up the paths and the offscreen platform)
import study_synthetic as ss  # noqa: E402
from gazewake_qt import study_corrections, study_scan, study_settings  # noqa: E402
from gazewake_qt.study_model import Correction, StudyError, StudySettings  # noqa: E402

HAVE_QT = base.HAVE_QT
setUpModule, tearDownModule = base.setUpModule, base.tearDownModule
SMALL = "1366x768@1.5"                                                 # 910 x 512 in the sizes of the program
D1 = "2031-03-04"
JUNK = ("banana", "", "1", "true", "[1, 2]", "{\"v\": 1, \"d\": ", "{\"v\": 2, \"d\": []}", "{\"v\": 1, \"d\": null}", "{\"v\": 1, \"d\": 7}", "{\"v\": 1, \"d\": \"x\"}",
        "{\"v\": 1, \"d\": {}}", "{\"v\": 1, \"d\": {\"size\": [0, -1]}}", "{\"v\": 1, \"d\": {\"size\": [\"a\", \"b\"]}}", "{\"v\": 1, \"d\": {\"size\": [5000000, 5]}}", "x" * 5000)

if HAVE_QT:
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, QSettings, Qt, Signal
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLabel, QWidget

    import test_study_compare as tables  # noqa: E402  (made-up per-minute tables)
    from gazewake_qt import data, screens, study_adddialog, study_fix, study_zonedialog, ui_memory
    from gazewake_qt import study_compare as sc
    from gazewake_qt import study_window as sw
    from gazewake_qt.study_timeline import LocalClock

    pump = base.pump
    _TICK = threading.Event()                                          # never set: waiting for it lets the worker threads run

    def wait(condition, what: str = "the condition", seconds: float = 30.0) -> None:
        until = time.monotonic() + seconds
        while True:
            pump()
            if condition():
                return
            if time.monotonic() > until:
                raise AssertionError(f"waited too long for {what}")
            _TICK.wait(0.005)

    def turn(milliseconds: int = 60) -> None:
        until = time.monotonic() + milliseconds / 1000.0
        pump()
        while time.monotonic() < until:
            _TICK.wait(0.005)
            pump()

    def click(widget) -> None:
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        pump()

    def key(widget, *keys) -> None:
        widget.setFocus()
        for each in keys:
            QTest.keyClick(widget, each)
        pump()

    def wheel(widget, steps: int = -1):
        """One turn of the mouse wheel (steps below 0: down) with the pointer over the middle of `widget`, handed on as Qt does it: a widget that does not take the
        event (it ignores it) passes it to its parent. Returns the widget that took it, None when none did."""
        spot, w = QPoint(widget.width() // 2, widget.height() // 2), widget
        while w is not None:
            ev = QWheelEvent(QPointF(spot), QPointF(w.mapToGlobal(spot)), QPoint(0, 0), QPoint(0, 120 * steps), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                             Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(w, ev)
            if ev.isAccepted():
                pump()
                return w
            if w.isWindow() or w.parentWidget() is None:
                break
            spot, w = w.mapTo(w.parentWidget(), spot), w.parentWidget()
        pump()
        return None

    def listing(folder) -> dict:
        """Every name below `folder` with its kind, size and hash (not the time of change of a folder)."""
        return {name: (entry[0],) if entry[0] == "folder" else entry for name, entry in ss.snapshot(folder).items()}

    def memory_of(ini) -> "ui_memory.UiMemory":
        return ui_memory.UiMemory.for_path(ini)

    def kept_names(ini) -> list:
        return sorted(k for k in QSettings(str(ini), QSettings.Format.IniFormat).allKeys() if k.startswith("ui/"))

    def window_keeper(widget):
        found = [c for c in widget.findChildren(QObject) if isinstance(c, ui_memory.WindowKeeper)]
        return found[0] if found else None

    def texts(widget) -> str:
        return "\n".join(label.text() for label in widget.findChildren(QLabel))

    def choose(box, name: str) -> None:
        """What a person does: the text of the box is selected and the name typed in over it (the change is then noticed as such); no name: the text is deleted."""
        box.setFocus()
        box.lineEdit().selectAll()
        if name:
            QTest.keyClicks(box.lineEdit(), name)
        else:
            QTest.keyClick(box.lineEdit(), Qt.Key.Key_Delete)
        pump()

    def plain(tip: str) -> str:
        """A tool tip as the person reads it (the program's tips are rich text)."""
        return html.unescape(re.sub(r"<[^>]+>", "", tip or "")).replace(chr(10), " ")

    def gone(widget) -> bool:
        """The widget was closed and deleted, or is not shown."""
        return not shiboken6.isValid(widget) or not widget.isVisible()

    class FakeFix(QDialog):
        """Stands for the "Fix time" dialog."""
        changed = Signal()

        def __init__(self, info, participant, parent):
            super().__init__(parent)

    class FakeAdd(QDialog):
        """Stands for the "Add data" dialog."""
        adding = Signal()
        added = Signal(object)

        def __init__(self, folder, info, parent, paths):
            super().__init__(parent)
            self.changed_files = False

        def add_paths(self, paths):
            return True

    def delete_what_was_closed() -> None:
        """Windows that are closed are deleted at once: those that pile up would make every later change of the style sheet slower."""
        gc.collect()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        pump()

    class Case(base.QtCase):
        def setUp(self):
            self.addCleanup(delete_what_was_closed)                       # runs last
            super().setUp()
            for name in ("getOpenFileName", "getOpenFileNames", "getExistingDirectory", "getSaveFileName", "exec"):
                patch = mock.patch.object(QFileDialog, name, side_effect=AssertionError("a test opened a file dialog"))
                patch.start()
                self.addCleanup(patch.stop)

        def tidy(self):
            for w in self.keep:
                if isinstance(w, sw.StudyWindow) and w.zone_dialog is not None:
                    w.zone_dialog.reject()
            super().tidy()

        # ---------------------------------------------------------------------------------------------------------------------- made-up studies
        def new_study(self, days=None, weather=True, **options) -> Path:
            root = base.fresh("zones") / "x" / "y" / "z" / "study"
            root.mkdir(parents=True)
            self.built = ss.build_study(root, [ss.Day(ss.DAY1, [ss.Person("P01", "10:00", walk_min=3), ss.Person("P02", "13:30", walk_min=3)])]
                                        if days is None else days, weather=weather, **options)
            self.data = str(self.built.data)
            return root

        def own_settings(self, root: Path, value) -> Path:
            path = root / "_gazewake" / "settings.json"
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode("utf-8"))
            return path

        def study(self, root, ini=None, **kw):
            """A study window on a made-up study: the real reading, no viewer."""
            w = sw.StudyWindow(self.themes, settings_path=ini, folder=str(root), choose_folder=lambda parent, start: "", **kw)
            self.keep.append(w)
            w.resize(1280, 700)
            w.show()
            pump()
            self.settle(w)
            return w

        def dialog(self, root, data=None, ini=None, parent=None, **options) -> "study_zonedialog.ZoneDialog":
            memory = memory_of(ini) if ini else None
            d = study_zonedialog.ZoneDialog(str(root), str(data if data is not None else self.data), parent, thememgr=self.themes, ui_memory=memory, **options)
            self.keep.append(d)
            return d

        def open_zones(self, w):
            self.assertTrue(w.time_zones(), w.message.text())
            d = w.zone_dialog
            pump()
            if window_keeper(d) is not None:
                wait(lambda: window_keeper(d).ready, "the dialog to settle")
            return d

    # ========================================================================================================================= the dialog
    class Showing(Case):
        def test_it_shows_what_the_study_has_and_where_each_value_comes_from(self):
            root = self.new_study()
            d = self.dialog(root)
            self.assertEqual((d.local_box.currentText(), d.air_box.currentText()), ("Europe/Vienna", "Europe/Vienna"))
            self.assertEqual(d.local_now.text(), "Now: Europe/Vienna, from the program's default (Europe/Vienna).")
            self.assertEqual(d.air_now.text(), "Now: Europe/Vienna, from the program's default (Europe/Vienna).")
            self.assertEqual(d.changes_label.text(), "Saved time changes in this study: none.")
            self.own_settings(root, {"local_tz": "Europe/Prague"})
            d = self.dialog(root)
            self.assertEqual(d.local_now.text(), "Now: Europe/Prague, from this study's own settings file.")
            self.assertEqual(d.air_now.text(), "Now: Europe/Vienna, from the program's default (Europe/Vienna).", "a name that the own file leaves out is the default")
            (root / "_gazewake" / "settings.json").unlink()
            older = root / "database" / "config" / "settings.json"
            older.parent.mkdir(parents=True)
            older.write_text(json.dumps({"local_tz": "Europe/Budapest", "atmotube_tz": "Europe/Prague"}), encoding="utf-8")
            d = self.dialog(root)
            self.assertEqual(d.local_now.text(), "Now: Europe/Budapest, from the settings file of the older database program.")
            self.assertEqual(d.air_now.text(), "Now: Europe/Prague, from the settings file of the older database program.")

        def test_it_says_whether_the_study_has_saved_time_changes(self):
            root = self.new_study()
            study_corrections.add(root, "gps", D1, "P01", 60, "made-up reason", now=1_900_000_000)
            study_corrections.add(root, "air", D1, None, 120, "made-up reason", now=1_900_000_000)
            gone = study_corrections.add(root, "wrist", D1, "P02", 30, "made-up reason", now=1_900_000_000)
            study_corrections.remove(root, gone.id, now=1_900_000_100)
            d = self.dialog(root)
            self.assertEqual(d.changes_label.text(), "Saved time changes in this study: 2 (air sensor 1, phone gps 1). They stay, as described below.")
            (root / "_gazewake" / "corrections.json").write_text("{broken", encoding="utf-8")
            d = self.dialog(root)
            self.assertIn("could not be counted", d.changes_label.text())
            self.assertTrue(d.local_box.isEnabled() and d.save_btn.isEnabled(), "the zones can be chosen all the same")

        def test_it_says_in_plain_words_what_saving_does(self):
            d = self.dialog(self.new_study())
            words = texts(d)
            for part in ("Clock of the people", "Clock of the air sensor", "the day folders", "the air-sensor files", "UTC+01:00", "What saving does", "study.sqlite is built again",
                         "Saved time changes (\"Fix time\") stay as they are", "fixed number of seconds", "None is renamed, moved or worked out again",
                         "look at it again with \"Fix time\"", "next or the earlier date", "stays in its day folder", "midnight", "added later", "settings.json",
                         "The data files are never changed"):
                self.assertIn(part, words)

        def test_the_boxes_are_lists_that_can_be_searched_and_that_take_any_valid_name(self):
            d = self.dialog(self.new_study())
            for box in (d.local_box, d.air_box):
                self.assertTrue(box.isEditable())
                self.assertEqual(box.itemText(0), "UTC")
                self.assertGreater(box.count(), 50)
                completer = box.completer()
                self.assertEqual(completer.filterMode(), Qt.MatchFlag.MatchContains)
                self.assertEqual(completer.caseSensitivity(), Qt.CaseSensitivity.CaseInsensitive)
            completer = d.local_box.completer()
            completer.setCompletionPrefix("udapes")                      # a part from the middle, in small letters
            found = [completer.completionModel().index(row, 0).data() for row in range(completer.completionCount())]
            self.assertEqual(found, ["Europe/Budapest"])
            completer.setCompletionPrefix("amer")
            self.assertGreater(completer.completionCount(), 5)
            self.assertEqual(d.local_box.accessibleName(), "Time zone of the clock of the people")
            self.assertEqual(d.air_box.accessibleName(), "Time zone of the air sensor")

        def test_z7_a_pc_without_a_list_of_zones_is_offered_the_built_in_one_and_takes_any_valid_name(self):
            with mock.patch.object(study_settings, "_names_of_the_pc", return_value=[]):
                root = self.new_study()
                d = self.dialog(root)
                self.assertEqual([d.local_box.itemText(i) for i in range(d.local_box.count())], list(study_settings.COMMON_ZONES))
                choose(d.local_box, "Pacific/Chatham")                                  # valid, and not in the list
                self.assertEqual(d.local_note.text(), "")
                self.assertTrue(d.save())
                self.assertEqual(study_scan.load_settings(root, self.data).local_tz, "Pacific/Chatham")

        def test_z7_names_are_accepted_and_refused_as_they_are_typed(self):
            d = self.dialog(self.new_study())
            for name in ("Europe/Budapest", "Europe/Prague", "UTC", "europe/prague", " Asia/Tokyo "):
                choose(d.local_box, name)
                self.assertEqual(d.local_note.text(), "", name)
            sentence = "The time zone 'Mars/Phobos' is not known. Use a name like Europe/Vienna, Europe/Berlin or UTC."
            choose(d.air_box, "Mars/Phobos")
            self.assertEqual(d.air_note.text(), f"[!] {sentence}")
            choose(d.air_box, "")
            self.assertIn("No time zone was chosen", d.air_note.text())
            choose(d.air_box, "Europe/Prague")
            self.assertEqual(d.air_note.text(), "")

        def test_a_name_that_is_not_a_zone_is_not_saved_and_the_dialog_stays(self):
            root = self.new_study()
            d = self.dialog(root)
            before = listing(root)
            changed = []
            d.changed.connect(lambda: changed.append(1))
            choose(d.air_box, "Mars/Phobos")
            self.assertFalse(d.save())
            self.assertEqual(listing(root), before)
            self.assertEqual(changed, [])
            self.assertFalse(d.saved)
            self.assertIn("[!] Nothing was saved: a time zone is not right. The time zone 'Mars/Phobos' is not known.", d.message.text())
            d.show()
            pump()
            self.assertFalse(d.save())
            self.assertTrue(d.isVisible(), "still open")
            choose(d.air_box, "Europe/Prague")
            self.assertEqual(d.message.text(), "", "the sentence about the earlier try goes when the name is changed")
            self.assertTrue(d.save())

        def test_a_file_that_cannot_be_used_is_said_and_nothing_can_be_saved(self):
            root = self.new_study()
            self.own_settings(root, b"{broken")
            d = self.dialog(root)
            self.assertIn("[!] The time zones cannot be changed now.", d.message.text())
            self.assertIn("damaged", d.message.text())
            self.assertFalse(d.save_btn.isEnabled() or d.local_box.isEnabled() or d.air_box.isEnabled())
            self.assertFalse(d.save())
            self.assertEqual((root / "_gazewake" / "settings.json").read_bytes(), b"{broken")
            self.assertNotIn(str(root), d.message.text())

        def test_a_save_that_fails_is_said_and_can_be_tried_again(self):
            root = self.new_study()
            real = study_settings.save_zones
            tries = []

            def failing_first(*args):
                tries.append(args)
                if len(tries) == 1:
                    raise StudyError("The time zones could not be saved in the folder _gazewake of the study. Nothing was changed.")
                return real(*args)

            d = self.dialog(root, save=failing_first)
            changed = []
            d.changed.connect(lambda: changed.append(1))
            before = listing(root)
            choose(d.local_box, "Europe/Budapest")
            self.assertFalse(d.save())
            self.assertEqual((listing(root), changed, d.saved), (before, [], False))
            self.assertEqual(d.message.text(), "[!] Nothing was saved. The time zones could not be saved in the folder _gazewake of the study. Nothing was changed.")
            self.assertTrue(d.save())
            self.assertEqual((changed, d.saved), ([1], True))
            self.assertEqual(tries[1], (str(root), self.data, "Europe/Budapest", "Europe/Vienna"))
            self.assertFalse(d.save(), "a dialog is used once")
            self.assertEqual(len(tries), 2)

        def test_saving_writes_the_file_and_tells_once(self):
            root = self.new_study()
            d = self.dialog(root)
            changed = []
            d.changed.connect(lambda: changed.append(1))
            finished = []
            d.finished.connect(finished.append)
            choose(d.local_box, "Europe/Budapest")
            choose(d.air_box, "Europe/Prague")
            click(d.save_btn)
            self.assertEqual((changed, finished, d.saved), ([1], [QDialog.DialogCode.Accepted.value], True))
            self.assertEqual(json.loads((root / "_gazewake" / "settings.json").read_text())["local_tz"], "Europe/Budapest")
            self.assertEqual(study_scan.load_settings(root, self.data), StudySettings(local_tz="Europe/Budapest", air_tz="Europe/Prague"))
            self.assertEqual(d.settings, study_scan.load_settings(root, self.data))
            self.assertEqual(sorted(os.listdir(root / "_gazewake")), ["settings.json", "weather"])

        def test_z8_cancel_and_an_unchanged_choice_write_nothing_and_make_no_file(self):
            root = self.new_study(weather=False)
            self.assertFalse((root / "_gazewake").exists())
            before = listing(root)
            for how in ("cancel button", "escape", "reject", "save unchanged", "typed and typed back"):
                with self.subTest(how):
                    save = mock.Mock(side_effect=AssertionError("the writer was asked"))
                    d = self.dialog(root, save=save)
                    changed, finished = [], []
                    d.changed.connect(lambda: changed.append(1))
                    d.finished.connect(finished.append)
                    d.show()
                    pump()
                    if how == "cancel button":
                        choose(d.local_box, "Europe/Budapest")
                        click(d.cancel_btn)
                    elif how == "escape":
                        choose(d.air_box, "UTC")
                        QTest.keyClick(d, Qt.Key.Key_Escape)
                    elif how == "reject":
                        d.reject()
                    elif how == "save unchanged":
                        click(d.save_btn)
                    else:
                        choose(d.local_box, "Europe/Budapest")
                        choose(d.local_box, "europe/vienna")
                        click(d.save_btn)
                    pump()
                    self.assertEqual((changed, finished, d.saved, d.isVisible()), ([], [QDialog.DialogCode.Rejected.value], False, False))
                    save.assert_not_called()
                    self.assertEqual(listing(root), before)
                    self.assertFalse((root / "_gazewake").exists(), "no folder, no file")

        def test_z8_the_same_with_the_real_writer_and_an_older_file(self):
            root = self.new_study()
            older = root / "database" / "config" / "settings.json"
            older.parent.mkdir(parents=True)
            older.write_text(json.dumps({"local_tz": "Europe/Berlin", "reference_stations": [3]}), encoding="utf-8")
            before = ss.snapshot(root)
            d = self.dialog(root)
            self.assertEqual(d.local_box.currentText(), "Europe/Berlin")
            click(d.save_btn)                                                          # nothing was changed
            self.assertEqual(ss.snapshot(root), before, "not even a time of change")

    # ========================================================================================================================= keys and the small screen
    class KeysAndSize(Case):
        def test_tab_goes_through_the_boxes_and_the_buttons_in_order(self):
            d = self.dialog(self.new_study())
            d.show()
            d.activateWindow()
            pump()
            owners = (("local", d.local_box), ("air", d.air_box), ("text", d.area), ("save", d.save_btn), ("cancel", d.cancel_btn))

            def where():
                focus = self.app.focusWidget()
                return next((name for name, owner in owners if focus is owner or owner.isAncestorOf(focus)), repr(focus))

            seen = [where()]
            for _ in range(5):
                QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
                pump()
                seen.append(where())
            self.assertEqual(seen[0], "local", "the first box has the focus when the dialog opens")
            order = [name for i, name in enumerate(seen) if i == 0 or name != seen[i - 1]]
            self.assertEqual(order, ["local", "air", "text", "save", "cancel", "local"], seen)
            QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Backtab)
            pump()
            self.assertEqual(where(), "cancel")

        def test_enter_in_a_box_saves_nothing_and_closes_nothing_and_enter_on_a_button_presses_it(self):
            root = self.new_study()
            d = self.dialog(root)
            d.show()
            pump()
            choose(d.local_box, "Europe/Budapest")
            before = listing(root)
            key(d.local_box.lineEdit(), Qt.Key.Key_Return)
            key(d.local_box, Qt.Key.Key_Enter)
            self.assertEqual((d.saved, d.isVisible(), listing(root)), (False, True, before))
            d.save_btn.setFocus()
            QTest.keyClick(d.save_btn, Qt.Key.Key_Return)
            pump()
            self.assertTrue(d.saved)
            self.assertEqual(study_scan.load_settings(root, self.data).local_tz, "Europe/Budapest")

        def test_escape_closes_and_writes_nothing(self):
            root = self.new_study(weather=False)
            d = self.dialog(root)
            d.show()
            pump()
            choose(d.local_box, "Europe/Budapest")
            QTest.keyClick(d, Qt.Key.Key_Escape)
            pump()
            self.assertFalse(d.isVisible())
            self.assertFalse((root / "_gazewake").exists())

        def test_the_dialog_fits_a_laptop_screen_of_1366_by_768_at_150_percent(self):
            area = screens.parse_screen_spec(SMALL)[0].available
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": SMALL}):
                d = self.dialog(self.new_study())
                d.show()
                d.activateWindow()
                pump()
                self.assertLessEqual((d.width(), d.height()), (area.w, area.h))
                self.assertLessEqual(d.minimumSizeHint().width(), 895)
                self.assertLessEqual(d.minimumSizeHint().height(), 432)
                for button in (d.save_btn, d.cancel_btn):
                    spot = button.mapTo(d, QPoint(0, 0))
                    self.assertTrue(d.rect().contains(spot) and d.rect().contains(spot + QPoint(button.width() - 1, button.height() - 1)), button.text())
                for box in (d.local_box, d.air_box):                                 # the text scrolls: whatever has the focus is brought into view
                    box.setFocus()
                    pump()
                    view = d.area.viewport()
                    spot = box.mapTo(view, QPoint(0, 0))
                    self.assertTrue(view.rect().contains(spot) and view.rect().contains(spot + QPoint(box.width() - 1, box.height() - 1)), box.accessibleName())
                d.resize(*study_zonedialog.MIN_SIZE)
                pump()
                self.assertGreater(d.area.verticalScrollBar().maximum(), 0, "the smallest dialog scrolls instead of cutting the text")
                self.assertEqual(d.area.horizontalScrollBar().maximum(), 0, "and never sideways")

        def test_the_dialog_is_not_wider_than_it_needs_on_a_large_screen(self):
            d = self.dialog(self.new_study())
            self.assertLessEqual((d.width(), d.height()), study_zonedialog.DEFAULT_SIZE)

    # ========================================================================================================================= what is kept
    class Memory(Case):
        def test_z10_the_size_comes_back_and_nothing_else_is_kept(self):
            ini = base.fresh("zones.ini")
            root = self.new_study()
            w = self.study(root, ini)
            d = self.open_zones(w)
            usual = (d.width(), d.height())
            d.resize(640, 410)
            choose(d.local_box, "Europe/Budapest")                                       # typed, not saved: not kept
            click(d.cancel_btn)
            self.assertIsNone(w.zone_dialog)
            self.assertEqual(memory_of(ini).get_data("dialogs/zones"), {"size": [640, 410]})
            self.assertIn("ui/dialogs/zones", kept_names(ini))
            self.assertEqual([n for n in kept_names(ini) if "zone" in n or "budapest" in n.lower()], ["ui/dialogs/zones"])
            d = self.open_zones(w)
            self.assertEqual((d.width(), d.height()), (640, 410))
            self.assertNotEqual(usual, (640, 410))
            self.assertEqual(d.local_box.currentText(), "Europe/Vienna", "what was typed and not saved starts afresh")
            click(d.cancel_btn)
            w.close()
            w2 = self.study(root, ini)
            self.assertEqual((self.open_zones(w2).width(), w2.zone_dialog.height()), (640, 410), "as before the program ended")

        def test_closing_the_study_window_keeps_the_size_of_the_open_dialog(self):
            ini = base.fresh("zones-closing.ini")
            w = self.study(self.new_study(), ini)
            self.open_zones(w).resize(660, 420)
            w.close()
            self.assertEqual(memory_of(ini).get_data("dialogs/zones"), {"size": [660, 420]})
            self.assertIsNone(w.zone_dialog)

        def test_a_size_of_a_large_screen_is_cut_on_a_small_one_and_kept(self):
            ini = base.fresh("zones-small.ini")
            memory_of(ini).put_data("dialogs/zones", {"size": [2000, 1200]})
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": SMALL}):
                w = self.study(self.new_study(), ini)
                d = self.open_zones(w)
                self.assertLessEqual(d.width(), 910)
                self.assertLessEqual(d.height(), 512)
                d.reject()
            self.assertEqual(memory_of(ini).get_data("dialogs/zones"), {"size": [2000, 1200]})

        def test_damaged_sizes_and_no_settings_file_give_the_usual_dialog(self):
            w = self.study(self.new_study())
            d = self.open_zones(w)
            usual = (d.width(), d.height())
            self.assertFalse(w.ui_memory.stores)
            self.assertIsNone(window_keeper(d))
            d.reject()
            for i, junk in enumerate(JUNK):
                ini = base.fresh(f"zones-junk{i}.ini")
                q = QSettings(str(ini), QSettings.Format.IniFormat)
                q.setValue("ui/dialogs/zones", junk)
                q.sync()
                w = self.study(self.new_study(), ini)
                d = self.open_zones(w)
                self.assertEqual((d.width(), d.height()), usual, junk[:30])
                d.reject()
                w.close()

    # ========================================================================================================================= the study window
    class WindowButton(Case):
        def test_the_button_is_in_the_top_row_between_add_data_and_compare_values_and_fits_the_smallest_window(self):
            w = self.study(self.new_study())
            self.assertEqual(w.zone_btn.text(), "Time zones...")
            w.resize(*sw.MIN_SIZE)
            pump()
            row = [w.open_btn, w.add_btn, w.zone_btn, w.compare_btn]
            for a, b in zip(row, row[1:]):
                self.assertLessEqual(a.geometry().right(), b.geometry().left(), f"{a.text()} / {b.text()}")
                self.assertEqual(a.geometry().top(), b.geometry().top())
            self.assertLessEqual(w.compare_btn.geometry().right(), w.width())
            self.assertGreater(w.folder_label.width(), 60, "the path keeps a little room")
            self.assertTrue(all(b.isVisible() for b in row))

        def test_tab_goes_from_add_data_to_time_zones_to_compare_values(self):
            w = self.study(self.new_study())
            w.activateWindow()
            pump()
            w.open_btn.setFocus()
            for widget in (w.add_btn, w.zone_btn, w.compare_btn, w.list, w.participant_btn, w.walk_btn, w.day_btn, w.fix_btn, w.export_btn, w.timeline, w.findings):
                QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
                self.assertIs(self.app.focusWidget(), widget)

        def test_it_can_be_pressed_for_a_study_and_for_a_folder_that_holds_no_data_yet_and_not_before(self):
            w = sw.StudyWindow(self.themes, folder=None, choose_folder=lambda parent, start: "")
            self.keep.append(w)
            self.assertFalse(w.zone_btn.isEnabled())
            self.assertIn("Open a study folder first", plain(w.zone_btn.toolTip()))
            self.assertFalse(w.time_zones())
            w.close()
            w = self.study(self.new_study())
            self.assertTrue(w.zone_btn.isEnabled())
            self.assertIn("Choose the time zones of this study", plain(w.zone_btn.toolTip()))
            empty = base.fresh("empty")
            empty.mkdir()
            w.open_folder(empty)
            self.assertFalse(w.zone_btn.isEnabled(), "while the folder is read")
            self.assertIn("Wait until the folder has been read.", plain(w.zone_btn.toolTip()))
            self.settle(w)
            self.assertEqual((w.info, w.new_folder), (None, str(empty)))
            self.assertTrue(w.zone_btn.isEnabled())

        def test_it_waits_for_the_other_dialogs_and_they_wait_for_it(self):
            w = self.study(self.new_study(), fix_dialog=FakeFix, add_dialog=FakeAdd)
            self.assertTrue(w.fix_time())
            self.assertFalse(w.zone_btn.isEnabled())
            self.assertIn("Close the \"Fix time\" window first.", plain(w.zone_btn.toolTip()))
            self.assertFalse(w.time_zones())
            w.fix_dialog.reject()
            pump()
            self.assertTrue(w.add_data())
            self.assertFalse(w.zone_btn.isEnabled())
            self.assertIn(sw.ADD_OPEN, plain(w.zone_btn.toolTip()))
            self.assertFalse(w.time_zones())
            w.add_dialog.reject()
            pump()
            d = self.open_zones(w)
            for button in (w.zone_btn, w.add_btn, w.fix_btn, w.compare_btn, w.export_btn, w.participant_btn):
                self.assertFalse(button.isEnabled(), button.text())
            self.assertIn(sw.ZONES_OPEN, plain(w.zone_btn.toolTip()))
            self.assertFalse(w.add_data())
            self.assertFalse(w.fix_time())
            self.assertFalse(w.time_zones(), "one at a time")
            calls = []
            w._scan = lambda *a, **k: calls.append(a)
            w.open_folder(w.info.root)
            self.assertEqual((w.message.text(), calls, w.is_scanning), (sw.ZONES_OPEN, [], False), "no folder is read while the dialog is open")
            w.open_dialog()
            self.assertEqual(w.message.text(), sw.ZONES_OPEN)
            d.reject()
            pump()
            self.assertTrue(w.zone_btn.isEnabled() and w.fix_btn.isEnabled())

        def test_a_dialog_that_cannot_be_made_is_said(self):
            def broken(folder, data_folder, parent):
                raise RuntimeError("secret")

            w = self.study(self.new_study(), zone_dialog=broken)
            with mock.patch("traceback.print_exc"):
                self.assertFalse(w.time_zones())
            self.assertEqual(w.message.text(), "[!] The \"Time zones\" window could not be opened (RuntimeError).")
            self.assertIsNone(w.zone_dialog)
            self.assertTrue(w.zone_btn.isEnabled())

        def test_closing_the_window_closes_the_dialog_and_writes_nothing(self):
            root = self.new_study(weather=False)
            w = self.study(root)
            d = self.open_zones(w)
            choose(d.local_box, "Europe/Budapest")
            before = listing(root)
            w.close()
            pump()
            self.assertIsNone(w.zone_dialog)
            self.assertTrue(gone(d))
            self.assertEqual(listing(root), before)

    class WindowSaves(Case):
        def test_z9_after_a_save_the_window_is_locked_reads_the_folder_again_and_shows_the_new_zone(self):
            ini = base.fresh("save.ini")
            root = self.new_study()
            w = self.study(ini=ini, root=root)
            walk_start = w.current_participant().walk.start_s
            self.assertEqual((w.timeline.clock.requested, w.timeline.clock.hhmm(walk_start)), ("Europe/Vienna", "10:00"))
            self.assertEqual(w.current_participant().sources["gps"].detail, "Recorded 10:00 to 10:03 (3 min).")
            loaded, seen = [], {}
            w.studyLoaded.connect(loaded.append)
            d = self.open_zones(w)
            d.changed.connect(lambda: seen.update(stale=w.stale, why=w._stale_why, buttons={b.text(): (b.isEnabled(), b.toolTip()) for b in (
                w.fix_btn, w.add_btn, w.compare_btn, w.export_btn, w.participant_btn, w.zone_btn)}))
            choose(d.local_box, "Europe/Athens")
            self.assertTrue(d.save())
            self.assertTrue(seen["stale"], "out of date from the moment it was saved")
            self.assertEqual(seen["why"], sw.STALE_ZONES)
            for text, (enabled, tip) in seen["buttons"].items():
                self.assertFalse(enabled, text)
                self.assertIn("the time zones of the study were changed", tip.lower().replace("\n", " "), text)
            self.assertIsNone(w.zone_dialog)
            self.assertTrue(w.is_scanning, "the folder is read again as soon as the dialog is closed")
            self.assertIn("The time zones were saved. Reading the study folder again, so that they are used.", w.message.text())
            self.settle(w)
            self.assertEqual(len(loaded), 1)
            self.assertFalse(w.stale)
            self.assertEqual(w.info.settings.local_tz, "Europe/Athens")
            self.assertEqual(w.info.settings.air_tz, "Europe/Vienna")
            self.assertEqual((w.timeline.clock.requested, w.timeline.clock.hhmm(walk_start)), ("Europe/Athens", "11:00"), "the timeline shows the new clock")
            self.assertEqual(w.current_participant().sources["gps"].detail, "Recorded 11:00 to 11:03 (3 min).")
            self.assertEqual(w.current_participant().pid, "P01", "the participant that was shown is shown again")
            self.assertEqual(w.message.text(), "The time zones were saved.")
            for button in (w.fix_btn, w.add_btn, w.compare_btn, w.export_btn, w.participant_btn, w.zone_btn):
                self.assertTrue(button.isEnabled(), button.text())
            d = self.open_zones(w)
            self.assertEqual(d.local_now.text(), "Now: Europe/Athens, from this study's own settings file.")
            self.assertEqual(d.air_now.text(), "Now: Europe/Vienna, from this study's own settings file.", "the first save wrote everything that was in force")
            d.reject()

        def test_z9_a_reading_that_is_stopped_leaves_the_study_locked_until_it_is_read(self):
            root = self.new_study()
            w = self.study(root)
            d = self.open_zones(w)
            choose(d.air_box, "Europe/Prague")
            self.assertTrue(d.save())
            self.assertTrue(w.is_scanning)
            w.cancel()
            self.assertFalse(w.is_scanning)
            self.assertTrue(w.stale)
            self.assertIn("Reading the folder was cancelled.", w.message.text())
            self.assertIn(sw.STALE_ZONES, w.message.text())
            self.assertFalse(w.fix_btn.isEnabled() or w.add_btn.isEnabled() or w.zone_btn.isEnabled() or w.export_btn.isEnabled())
            self.assertFalse(w.fix_time())
            self.assertFalse(w.time_zones())
            self.assertFalse(w.add_data())
            w.open_folder(root)
            self.settle(w)
            self.assertFalse(w.stale)
            self.assertEqual(w.info.settings.air_tz, "Europe/Prague")
            self.assertTrue(w.fix_btn.isEnabled() and w.zone_btn.isEnabled())

        def test_a_comparison_is_marked_out_of_date(self):
            root = self.new_study()
            w = self.study(root)
            w.comparison = self.stand_in_for_a_comparison()
            w._compare_stamp = w._compare_root = "made up"
            d = self.open_zones(w)
            choose(d.local_box, "Europe/Prague")
            self.assertTrue(d.save())
            self.assertEqual(w.comparison.marked, [sw.OUTDATED_ZONES])
            self.assertIn("time zones of the study were changed after these numbers were worked out", sw.OUTDATED_ZONES)
            self.settle(w)

        def stand_in_for_a_comparison(self):
            class Comparison(QWidget):
                is_out_of_date = False

                def __init__(self):
                    super().__init__()
                    self.marked = []

                def mark_out_of_date(self, text=""):
                    self.marked.append(text)
                    self.is_out_of_date = True

            return Comparison()

        def test_a_loading_viewer_is_stopped_and_an_open_one_is_told_to_be_opened_again(self):
            root = self.new_study()
            w = self.study(root)
            stopped = []
            w._loading = 1
            w.close_viewer = lambda: stopped.append(1) or True
            w.viewer_is_open = lambda: False
            d = self.open_zones(w)
            choose(d.local_box, "Europe/Prague")
            self.assertTrue(d.save())
            self.assertEqual(stopped, [1])
            self.assertIn(sw.STOPPED_ZONES, w.message.text())
            w._loading = None
            self.settle(w)
            self.assertEqual(w.message.text(), f"{sw.ZONES_SAVED} {sw.STOPPED_ZONES}")
            w.viewer_is_open = lambda: True
            d = self.open_zones(w)
            choose(d.local_box, "Europe/Budapest")
            self.assertTrue(d.save())
            self.assertIn(sw.OPEN_AGAIN, w.message.text())
            self.settle(w)
            self.assertEqual(w.message.text(), f"{sw.ZONES_SAVED} {sw.OPEN_AGAIN}")

        def test_z8_cancel_and_an_unchanged_choice_leave_the_window_as_it_was(self):
            root = self.new_study(weather=False)
            w = self.study(root)
            loaded = []
            w.studyLoaded.connect(loaded.append)
            before, shown = listing(root), w.message.text()
            for how in ("cancel", "unchanged"):
                d = self.open_zones(w)
                if how == "cancel":
                    choose(d.local_box, "Europe/Budapest")
                    click(d.cancel_btn)
                else:
                    click(d.save_btn)
                self.assertIsNone(w.zone_dialog)
                self.assertFalse(w.is_scanning or w.stale, how)
                self.assertEqual((loaded, w.message.text(), listing(root)), ([], shown, before), how)
                self.assertTrue(w.fix_btn.isEnabled() and w.zone_btn.isEnabled(), how)
            self.assertFalse((root / "_gazewake").exists())

        def test_a_folder_that_holds_no_data_yet_gets_its_zone_before_the_first_files(self):
            """A new study in another zone: the zone is chosen first, because files that are added are put under the day on its clock."""
            ini = base.fresh("new.ini")
            empty = base.fresh("new study")
            empty.mkdir()
            w = self.study(empty, ini)
            self.assertEqual((w.info, w.new_folder, w.stale), (None, str(empty), False))
            d = self.open_zones(w)
            self.assertEqual(d.local_now.text(), "Now: Europe/Vienna, from the program's default (Europe/Vienna).")
            self.assertEqual(d.changes_label.text(), "Saved time changes in this study: none.")
            choose(d.local_box, "Pacific/Auckland")
            choose(d.air_box, "Pacific/Auckland")
            self.assertTrue(d.save())
            self.assertFalse(w.stale, "nothing that is shown depended on the zones")
            self.assertTrue(w.is_scanning)
            self.settle(w)
            self.assertEqual((w.info, w.new_folder, w.stale), (None, str(empty), False))
            self.assertEqual(w.message.text(), f"{sw.ZONES_SAVED} {sw.STILL_EMPTY}")
            self.assertEqual(json.loads((empty / "_gazewake" / "settings.json").read_text())["local_tz"], "Pacific/Auckland")
            self.assertEqual(os.listdir(empty), ["_gazewake"])
            self.assertEqual(study_scan.load_settings(empty, empty), StudySettings(local_tz="Pacific/Auckland", air_tz="Pacific/Auckland"))
            self.assertTrue(w.add_btn.isEnabled() and w.zone_btn.isEnabled(), "the folder can still start a study")
            self.assertEqual(w.zone_btn.isEnabled(), True)

    # ========================================================================================================================= what follows the zones
    class Following(Case):
        def tokyo(self):
            info = base.made_up_study(str(base.fresh("tokyo")))
            return dataclasses.replace(info, settings=StudySettings(local_tz="Asia/Tokyo"))

        def test_z5_the_viewer_is_opened_on_the_clock_of_the_study(self):
            w = self.window(self.tokyo())
            with mock.patch.object(data, "resolve_time_zone", wraps=data.resolve_time_zone) as resolve:
                self.assertTrue(self.open_and_wait(w))
            resolve.assert_called_once_with("Asia/Tokyo")
            self.assertEqual(self.factory.made[0].kw["tz"], "Asia/Tokyo")

        def test_z5_the_timeline_follows_the_zone_of_the_study(self):
            w = self.window(self.tokyo())
            self.assertEqual(w.timeline.clock.requested, "Asia/Tokyo")
            start = w.current_participant().walk.start_s
            self.assertEqual(w.timeline.clock.hhmm(start), LocalClock("Asia/Tokyo").hhmm(start))
            self.assertEqual(w.timeline.clock.hhmm(start), "16:45", "09:45 in Vienna in summer is 07:45 UTC and 16:45 in Tokyo")

        def test_z5_the_moment_that_is_shown_in_the_video_is_named_on_the_clock_of_the_study(self):
            """The viewer here has no recording, so the video is not moved and the sentence says which minute it could not move to: that minute is written on the clock
            of the zone that is given (the one of the study that the moment was asked from)."""
            w = self.window(self.tokyo())
            minute = base.at(base.SUMMER, 9, 45)
            with mock.patch("traceback.print_exc"):
                said = {zone: w._show_minute(types.SimpleNamespace(rec=None), minute, "Opened.", zone) for zone in ("Asia/Tokyo", "Europe/Vienna", "UTC")}
            self.assertIn("The video could not be moved to the minute 16:45 ", said["Asia/Tokyo"])
            self.assertIn("The video could not be moved to the minute 09:45 ", said["Europe/Vienna"])
            self.assertIn("The video could not be moved to the minute 07:45 ", said["UTC"])

        def test_z5_the_fix_dialog_names_the_day_of_a_saved_change_on_the_clock_of_the_study(self):
            info = self.tokyo()
            made = Correction("0" * 15 + "1", "gps", base.SUMMER, "P01", 60, "made-up reason", "2031-06-03T20:30:00Z")
            d = study_fix.FixTimeDialog(info, info.participants[0], thememgr=self.themes)
            self.keep.append(d)
            self.assertEqual(d._date_of(made), "4 Jun 2031", "05:30 on the next day in Tokyo")
            other = dataclasses.replace(info, settings=StudySettings(local_tz="Europe/Vienna"))
            d = study_fix.FixTimeDialog(other, other.participants[0], thememgr=self.themes)
            self.keep.append(d)
            self.assertEqual(d._date_of(made), "3 Jun 2031", "22:30 in Vienna")

        def test_z5_compare_values_follows_the_zone_of_the_table(self):
            table = tables.lively_table()
            table.local_tz = "Asia/Tokyo"
            w = sc.CompareWindow(table, self.themes, background=False)
            self.keep.append(w)
            self.assertEqual(w.clock.requested, "Asia/Tokyo")

        def test_z5_add_data_starts_with_the_zone_of_the_study_and_takes_that_of_the_settings_when_it_has_looked(self):
            info = self.tokyo()
            d = study_adddialog.AddDataDialog(info.root, info, None, [], thememgr=self.themes, recognise=lambda *a, **k: [], plan=lambda *a, **k: [],
                                              settings_for=lambda target: StudySettings(local_tz="Asia/Tokyo"))
            self.keep.append(d)
            self.assertEqual(d._tz, "Asia/Tokyo")
            d = study_adddialog.AddDataDialog(info.root, None, None, [], thememgr=self.themes, recognise=lambda *a, **k: [], plan=lambda *a, **k: [],
                                              settings_for=lambda target: StudySettings(local_tz="Pacific/Auckland"))
            self.keep.append(d)
            self.assertEqual(d._tz, study_adddialog.DEFAULT_ZONE, "before anything was looked at")
            d.add_paths([__file__])
            wait(lambda: not d.busy, "the dialog")
            self.assertEqual(d._tz, "Pacific/Auckland", "the zone of the settings that the dialog was given for the folder")

        def test_z5_add_data_of_a_new_study_reads_the_zone_that_was_chosen_for_it(self):
            empty = base.fresh("new")
            empty.mkdir()
            study_settings.save_zones(empty, empty, "Pacific/Auckland", "Europe/Vienna")
            d = study_adddialog.AddDataDialog(str(empty), None, None, [], thememgr=self.themes, recognise=lambda *a, **k: [], plan=lambda *a, **k: [])
            self.keep.append(d)
            d.add_paths([__file__])
            wait(lambda: not d.busy, "the dialog")
            self.assertEqual(d._tz, "Pacific/Auckland")

        def test_no_zone_is_spelled_out_in_the_screens_of_the_study(self):
            """Only study_model.DEFAULT_ZONE, and the UTC that a screen starts with while it has no study to show: nothing else names a place."""
            import ast
            found = {}
            for path in sorted((ROOT / "gazewake_qt").glob("study_*.py")):
                tree = ast.parse(path.read_bytes())
                docs = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body
                        and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
                for node in ast.walk(tree):
                    if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs and "/" in node.value and \
                            node.value.split("/")[0] in ("Europe", "America", "Asia", "Africa", "Pacific", "Australia", "Atlantic") and " " not in node.value:
                        found.setdefault(path.name, set()).add(node.value)
            self.assertEqual(sorted(found), ["study_model.py", "study_settings.py"])
            self.assertEqual(found["study_model.py"], {"Europe/Vienna"})

    # ========================================================================================================================= what the review of the dialog asked for
    class AfterTheReview(Case):
        def older_study(self, content) -> Path:
            """A made-up study that has only the older database program's file (no file of its own)."""
            root = self.new_study()
            older = root / "database" / "config" / "settings.json"
            older.parent.mkdir(parents=True)
            older.write_text(json.dumps(content), encoding="utf-8")
            return root

        def test_the_dialog_says_when_the_older_programs_file_stops_being_read_and_that_is_true(self):
            root = self.new_study()
            d = self.dialog(root)
            self.assertEqual(d.state.source, "default")
            self.assertTrue(d.older_label.isHidden(), "no file at all")
            self.own_settings(root, {"local_tz": "Europe/Prague"})
            d = self.dialog(root)
            self.assertEqual(d.state.source, "own")
            self.assertTrue(d.older_label.isHidden(), "the study has a file of its own already")
            (root / "_gazewake" / "settings.json").unlink()
            for content in ({"reference_stations": [3], "reference_primary_station": 3}, {"local_tz": "Europe/Budapest", "reference_stations": [3]}):
                with self.subTest(content):
                    older = self.older_study(content) / "database" / "config" / "settings.json"
                    root = older.parents[2]
                    d = self.dialog(root)
                    self.assertEqual(d.state.source, "older")
                    self.assertFalse(d.older_label.isHidden(), "also when the older file names no zone: it is still the file that is read")
                    for part in ("4. ", "no settings file of its own", "weather stations", "copied", "no longer read", "left exactly as it is"):
                        self.assertIn(part, d.older_label.text())
            # what it says is true: the first save copies everything, leaves the older file as it is, and a later change of that file has no effect
            self.assertEqual(study_scan.load_settings(root, self.data).weather_stations, (3,))
            before = older.read_bytes()
            choose(d.local_box, "Europe/Prague")
            self.assertTrue(d.save())
            self.assertEqual(older.read_bytes(), before)
            self.assertEqual(json.loads((root / "_gazewake" / "settings.json").read_text(encoding="utf-8"))["weather_stations"], [3])
            older.write_text(json.dumps({"reference_stations": [9]}), encoding="utf-8")
            self.assertEqual(study_scan.load_settings(root, self.data).weather_stations, (3,), "the older file is no longer read")
            d = self.dialog(root)
            self.assertTrue(d.older_label.isHidden(), "and the dialog does not say it again")

        def test_the_mouse_wheel_scrolls_the_dialog_and_never_changes_a_zone(self):
            d = self.dialog(self.new_study())
            d.resize(*study_zonedialog.MIN_SIZE)
            d.show()
            d.activateWindow()
            pump()
            bar = d.area.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            for box in (d.local_box, d.air_box):
                for target in (box, box.lineEdit()):                      # the pointer is usually over the text of the box
                    with self.subTest((box.accessibleName(), type(target).__name__)):
                        box.setFocus()                                       # the box that has the focus is the one that a wheel could change
                        bar.setValue(0)
                        for steps in (-1, 1, -3):
                            took = wheel(target, steps)
                            self.assertEqual((d.local_box.currentText(), d.air_box.currentText()), ("Europe/Vienna", "Europe/Vienna"), f"{steps} turns")
                            self.assertIs(took, d.area.viewport(), "the box passed the turn on, and the scroll area took it")
                        self.assertGreater(bar.value(), 0, "the wheel scrolled the dialog instead")
            self.assertEqual((d.local_box.focusPolicy(), d.air_box.focusPolicy()), (Qt.FocusPolicy.StrongFocus,) * 2, "a turn of the wheel does not give a box the focus")

        def test_the_text_of_the_dialog_can_be_reached_and_scrolled_with_the_keyboard(self):
            d = self.dialog(self.older_study({"reference_stations": [3]}))
            d.resize(*study_zonedialog.MIN_SIZE)
            d.show()
            d.activateWindow()
            pump()
            bar = d.area.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            d.air_box.setFocus()
            QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
            pump()
            self.assertIs(self.app.focusWidget(), d.area, "the text is the next stop after the second box")
            self.assertEqual(bar.value(), 0)
            QTest.keyClick(d.area, Qt.Key.Key_PageDown)
            pump()
            self.assertGreater(bar.value(), 0)
            for _ in range(40):
                QTest.keyClick(d.area, Qt.Key.Key_Down)
            pump()
            self.assertEqual(bar.value(), bar.maximum(), "the end of the text, where the last paragraph is, can be reached")
            visible = d.area.viewport().rect()
            last = d.older_label
            self.assertTrue(visible.contains(last.mapTo(d.area.viewport(), QPoint(0, last.height() - 1))), "and the last line is in view then")
            for _ in range(40):
                QTest.keyClick(d.area, Qt.Key.Key_PageUp)
            pump()
            self.assertEqual(bar.value(), 0)
            QTest.keyClick(d.area, Qt.Key.Key_Tab)
            pump()
            self.assertIs(self.app.focusWidget(), d.save_btn)
            QTest.keyClick(d.save_btn, Qt.Key.Key_Backtab)
            pump()
            self.assertIs(self.app.focusWidget(), d.area)

        def test_the_text_shows_that_it_has_the_focus_and_nothing_moves(self):
            d = self.dialog(self.new_study())
            d.show()
            d.activateWindow()
            pump()
            d.cancel_btn.setFocus()
            pump()
            frame = d.area.viewport().geometry()
            spot = (1, d.area.height() // 2)
            plain = d.area.grab().toImage().pixelColor(*spot)
            d.area.setFocus()
            pump()
            self.assertIs(self.app.focusWidget(), d.area)
            self.assertNotEqual(d.area.grab().toImage().pixelColor(*spot), plain, "a frame appears at the edge")
            self.assertEqual(d.area.viewport().geometry(), frame, "and the text does not move")

        def test_the_default_size_shows_all_the_text_on_a_large_screen_and_nothing_is_cut_on_a_small_one(self):
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": "2560x1440@1"}):
                for content in (None, {"reference_stations": [3]}):
                    d = self.dialog(self.new_study() if content is None else self.older_study(content))
                    d.show()
                    pump()
                    self.assertEqual(d.area.verticalScrollBar().maximum(), 0, f"{d.width()} x {d.height()}: the text is all there, also the paragraph of the older file")
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": SMALL}):
                d = self.dialog(self.older_study({"reference_stations": [3]}))
                d.show()
                pump()
                self.assertLessEqual(d.height(), 432)
                self.assertGreater(d.area.verticalScrollBar().maximum(), 0, "scrolls here")

        def test_a_name_that_is_a_part_of_one_zone_gets_a_hint_and_is_never_taken_for_it(self):
            with mock.patch.object(study_settings, "_names_of_the_pc", return_value=[]):
                root = self.new_study()
                d = self.dialog(root)
                before = listing(root)
                choose(d.local_box, "Budapest")
                self.assertTrue(d.local_note.text().startswith("[!] The time zone 'Budapest' is not known. Use a name like Europe/Vienna"), d.local_note.text())
                self.assertTrue(d.local_note.text().endswith(" Did you mean Europe/Budapest? Choose it from the list that opens while you type."), d.local_note.text())
                self.assertEqual(d.local_box.currentText(), "Budapest", "nothing was put in the place of what was typed")
                self.assertFalse(d.save())
                self.assertIn("Did you mean Europe/Budapest?", d.message.text())
                self.assertTrue(d.message.text().startswith("[!] Nothing was saved: a time zone is not right."))
                self.assertEqual(listing(root), before)
                for text, hinted in (("Mars/Phobos", False), ("Europe/", False), ("Phobos", False), ("", False), ("ZZ", False), ("budapest", True), (" Prague ", True)):
                    with self.subTest(text):
                        choose(d.air_box, text)
                        self.assertEqual("Did you mean" in d.air_note.text(), hinted, d.air_note.text())
                        self.assertEqual(d.air_note.text().startswith("[!]"), True)
                choose(d.air_box, "Mars/Phobos")
                self.assertEqual(d.air_note.text(), "[!] The time zone 'Mars/Phobos' is not known. Use a name like Europe/Vienna, Europe/Berlin or UTC.")
                choose(d.local_box, "Europe/Budapest")                             # what the hint named, chosen
                self.assertEqual(d.local_note.text(), "")
                choose(d.air_box, "Europe/Budapest")
                self.assertTrue(d.save())
                self.assertEqual(study_scan.load_settings(root, self.data).local_tz, "Europe/Budapest")

        def test_a_zone_name_that_a_whole_name_contains_and_that_is_valid_gets_no_hint(self):
            with mock.patch.object(study_settings, "_names_of_the_pc", return_value=[]):
                d = self.dialog(self.new_study())
                choose(d.local_box, "UTC")
                self.assertEqual(d.local_note.text(), "")

        def test_a_file_that_reads_but_cannot_be_written_back_is_told_in_a_sentence_and_nothing_is_lost(self):
            root = self.new_study()
            content = b'{"local_tz": "Europe/Vienna", "note": "\\ud800"}'
            path = self.own_settings(root, content)
            d = self.dialog(root)
            self.assertTrue(d.save_btn.isEnabled(), "the file is read without a problem")
            before = listing(root)
            choose(d.local_box, "Europe/Budapest")
            self.assertFalse(d.save())
            self.assertFalse(d.saved)
            self.assertTrue(d.message.text().startswith("[!] Nothing was saved. "), d.message.text())
            self.assertIn("cannot be written down again", d.message.text())
            self.assertNotIn("codec", d.message.text())
            self.assertEqual((listing(root), path.read_bytes()), (before, content))
            self.assertEqual(sorted(os.listdir(root / "_gazewake")), ["settings.json", "weather"], "no lock file is left")


class SourceRules(unittest.TestCase):
    def test_this_file_is_ascii_with_lf_line_ends_and_small(self):
        raw = (ROOT / "tests" / "test_study_timezone_dialog.py").read_bytes()
        self.assertNotIn(b"\r", raw)
        raw.decode("ascii")
        self.assertLess(len(raw), 120_000)

    def test_the_window_still_loads_the_dialog_only_when_it_is_needed(self):
        import ast
        tree = ast.parse((ROOT / "gazewake_qt" / "study_window.py").read_bytes())
        top = []
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                top += [node.module or ""] + [a.name for a in node.names]
            elif isinstance(node, ast.Import):
                top += [a.name for a in node.names]
        self.assertFalse({"study_zonedialog", "study_settings"} & set(top), top)


if __name__ == "__main__":
    unittest.main()
