"""Cases that a review of the memory of the desktop app found: a maximised window that starts on a smaller screen (it ended the program), quitting with
several windows at once, windows that are taken apart, a tiny remembered place on a small screen, and a remembered folder that is gone.

Everything is made up while the test runs (tests/synthetic.py) and lives in a temporary folder: every window gets a settings file there and a folder for
the marks there, GAZEWAKE_HOME points there too and no file dialog is ever opened. The starts on screens of a real size run in CHILD processes on
offscreen screens from a config file (the headless platform has one fixed screen of 800 x 800 otherwise), so that an access violation of Qt fails one test
and not the whole run.

Run:   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_ui_memory_review.py        (without PySide6 only the check of the files runs)
"""
import gc
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_ui_memory as base  # noqa: E402  (sets up the paths and the offscreen platform)

HAVE_QT = base.HAVE_QT
setUpModule, tearDownModule = base.setUpModule, base.tearDownModule
CHILD = "--screen-child"
LARGE = (2560, 1440, "1")                                  # a screen's size in pixels and its scale
SMALL = (1366, 768, "1.5")
CHILD_LIMIT_S = 240


# ---------------------------------------------------------------------------------------------------------------------------------- the child process
def screen_child(step: str, folder: str, platform: str, scale: str) -> int:
    """One start of the viewer in a process of its own, on the offscreen screen of a config file in `folder` (its working directory). Prints a line of JSON."""
    os.environ["QT_QPA_PLATFORM"] = platform
    os.environ["QT_SCALE_FACTOR"] = scale
    os.environ.pop("GAZEWAKE_QT_SCREEN", None)
    from PySide6.QtCore import QEventLoop, QSettings, Qt, QTimer

    from gazewake_qt import appearance, data, screens
    from gazewake_qt.controller import Controller
    from gazewake_qt.window import MainWindow
    from qt_long_helpers import FakePlayer

    app = appearance.make_app()
    app.setQuitOnLastWindowClosed(False)
    tm = appearance.ThemeManager(app, "light")
    here = Path(folder)
    ini = str(here / "child.ini")
    loaded = data.load_all(str(here / "walk.zip"))

    def run(ms: int) -> None:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def stored():
        q = QSettings(ini, QSettings.Format.IniFormat)
        q.sync()
        return q.value("ui/viewer/arrangement")

    def sizes(win) -> dict:
        return {k: [d.width(), d.height()] for k, d in win.docks.items() if d.isVisible() and not d.visibleRegion().isEmpty()}

    if step == "write-window-only":                          # a settings file of the program before, of a person who never pressed "Save layout"
        q = QSettings(ini, QSettings.Format.IniFormat)
        for key, value in (("rect", "200 120 1500 1100"), ("screen", "S"), ("screen_geometry", "0 0 2560 1440"), ("maximized", "true"), ("dpr", "1")):
            q.setValue(f"window/{key}", value)
        q.sync()
    before = stored()
    ctl = Controller(loaded.rec, player=FakePlayer(loaded.rec.frame_ms, auto=True), tracks=loaded.tracks)
    win = MainWindow(loaded.rec, tm, settings_path=ini, controller=ctl, marks_dir=str(here / "marks"))
    win.setAnimated(False)
    win.fit_to_screen()                                      # as the program starts a viewer (window.Launcher)
    started = win.restore_startup()
    win.show()
    if step == "start-then-small":                           # the screen becomes a small one at once, while Qt still arranges the maximised window
        small = screens.parse_screen_spec("911x512", taskbar=40)
        win.screens_provider = lambda: list(small)
        win._screen_check()
        run(2500)
    else:
        run(1200)
    if step.startswith("make"):
        win.setGeometry(200, 120, 1500, 1100)
        run(300)
        win.showMaximized()
        run(500)
        if step in ("make-last", "make-favourite"):
            win.resizeDocks([win.docks["signals"], win.docks["video"]], [520, 900], Qt.Orientation.Horizontal)
        run(900)
        if step == "make-reset":                             # "Reset layout" on the maximised window: "the default" is what is remembered
            win.act_reset.trigger()
            run(900)
        if step == "make-favourite":
            win.act_save.trigger()
            run(300)
    out = {"started": started, "mode": win._layout_mode, "maximized": win.isMaximized(), "sizes": sizes(win)}
    if step == "start-normal":
        win.showNormal()                                     # the size behind the maximised one
        run(600)
        out["normal"] = list(win.geometry().getRect())
    win.close()
    run(300)
    if step == "make-favourite":                             # as a settings file of the program before: nothing "used the last time" yet
        q = QSettings(ini, QSettings.Format.IniFormat)
        q.remove("ui")
        q.sync()
    out["kept_unchanged"] = stored() == before
    out["has_arrangement"] = stored() is not None
    out["kind"] = json.loads(stored())["d"]["kind"] if stored() is not None else None
    print("CHILD " + json.dumps(out), flush=True)
    return 0


if __name__ == "__main__" and sys.argv[1:2] == [CHILD]:
    sys.exit(screen_child(*sys.argv[2:6]))


class SourceRules(unittest.TestCase):
    def test_the_new_file_is_ascii_with_lf_line_ends_and_small(self):
        raw = (ROOT / "tests" / "test_ui_memory_review.py").read_bytes()
        self.assertNotIn(b"\r", raw)
        raw.decode("ascii")
        self.assertLess(len(raw), 200_000)
        self.assertLessEqual(max(len(line) for line in raw.split(b"\n")), 160)


# ---------------------------------------------------------------------------------------------------------------------------------- a maximised window
@unittest.skipUnless(HAVE_QT, "needs PySide6")
class MaximisedOnASmallerScreen(unittest.TestCase):
    """Qt keeps a state given to a hidden, maximised window; re-arranging the panels meanwhile was an access violation that came back at every start."""

    def setUp(self):
        import synthetic
        self.folder = base.fresh("screens")
        self.folder.mkdir()
        synthetic.build_export_zip(self.folder / "walk.zip", seconds=15, deflate=False)

    def child(self, step: str, screen: tuple) -> dict:
        width, height, scale = screen
        name = f"screen_{width}x{height}.json"
        config = {"synchronousWindowSystemEvents": False, "windowFrameMargins": True,
                  "screens": [{"name": "S", "x": 0, "y": 0, "width": width, "height": height, "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}
        (self.folder / name).write_text(json.dumps(config), encoding="utf-8")
        env = dict(os.environ, GAZEWAKE_HOME=str(self.folder / "home"))
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), CHILD, step, str(self.folder),
               f"offscreen:configfile={name}", scale]                    # a relative name: the platform string is split at every colon
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=CHILD_LIMIT_S, env=env, cwd=str(self.folder),
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        said = [line for line in done.stdout.splitlines() if line.startswith("CHILD ")]
        self.assertEqual((done.returncode, len(said)), (0, 1), f"{step} on {width} x {height}: exit {done.returncode}\n{done.stderr[-1500:]}")
        self.assertNotIn("Traceback", done.stderr, step)
        return json.loads(said[0][6:])

    def there_and_back(self, make: str, started: str, has_arrangement: bool) -> None:
        made = self.child(make, LARGE)
        self.assertEqual((made["maximized"], made["mode"]), (True, "standard"), made)
        small = self.child("start", SMALL)
        self.assertEqual((small["started"], small["maximized"], small["mode"]), (started, True, "compact"), small)
        self.assertTrue(small["kept_unchanged"], "a start and a close on the small screen replaced nothing")
        again = self.child("start", LARGE)
        self.assertEqual((again["started"], again["maximized"], again["mode"]), (started, True, "standard"), again)
        self.assertEqual(again["sizes"], made["sizes"], "the panels have the sizes of the large screen again")
        self.assertEqual(again["has_arrangement"], has_arrangement)

    def test_the_arrangement_used_last_opens_compact_there_and_as_before_on_the_large_screen(self):
        self.there_and_back("make-last", "last", True)

    def test_a_saved_layout_of_the_program_before_opens_compact_there_too(self):
        self.there_and_back("make-favourite", "layout", False)

    def test_a_window_that_was_only_maximised_or_then_reset_opens_on_a_small_and_on_the_large_screen(self):
        for make, kind in (("make-maximised-only", "saved"), ("make-reset", "default")):
            (self.folder / "child.ini").unlink(missing_ok=True)
            made = self.child(make, LARGE)
            self.assertEqual((made["maximized"], made["kind"]), (True, kind), made)
            small = self.child("start", SMALL)
            self.assertEqual((small["started"], small["maximized"], small["mode"], small["kept_unchanged"]), ("last", True, "compact", True), small)
            again = self.child("start", LARGE)
            self.assertEqual((again["started"], again["maximized"], again["mode"]), ("last", True, "standard"), again)
            if kind == "saved":                                  # (default panels are sized anew by each start)
                self.assertEqual(again["sizes"], made["sizes"], again)

    def test_a_maximised_window_place_of_the_program_before_opens_on_a_small_screen(self):
        small = self.child("write-window-only", SMALL)
        self.assertEqual((small["started"], small["maximized"], small["mode"]), ("window", True, "compact"), small)

    def test_the_size_behind_the_maximised_window_is_the_one_it_had(self):
        self.child("make-last", LARGE)
        again = self.child("start-normal", LARGE)
        self.assertEqual(again["normal"], [200, 120, 1500, 1100], again)

    def test_a_screen_that_becomes_small_while_the_window_is_still_being_shown_gets_the_compact_layout(self):
        self.child("make-last", LARGE)
        seen = self.child("start-then-small", LARGE)
        self.assertEqual((seen["started"], seen["mode"], seen["maximized"]), ("last", "compact", True), seen)


# ---------------------------------------------------------------------------------------------------------------------------------- closing everything
@unittest.skipUnless(HAVE_QT, "needs PySide6")
class QuittingWithSeveralWindows(base.QtCase):
    """Windows ends the sign-in, or the program is told to quit: Qt closes every window, in an order of its own."""

    def arranged(self, ini):
        win = self.make(ini)
        for key, place in (("video2", (100, 100, 400, 300)), ("map", (220, 140, 420, 320))):
            win.docks[key].setFloating(True)
            win.docks[key].setGeometry(*place)
            win.docks[key].show()
        win.new_video_window()
        win.new_video_window()
        base.drain(4)
        base.pause(150)
        return win

    def parts(self, win) -> tuple:
        shown = tuple((k, win.docks[k].isFloating(), not win.docks[k].isHidden()) for k in ("video2", "map"))
        return shown + (len(win.extra_windows),)

    WHOLE = (("video2", True, True), ("map", True, True), 2)

    def test_parts_that_are_closed_just_before_the_main_window_are_still_there_the_next_time(self):
        ini = base.fresh("parts-first.ini")
        win = self.arranged(ini)
        self.assertEqual(self.parts(win), self.WHOLE)
        for part in (win.docks["video2"], *list(win.extra_windows), win.docks["map"]):
            part.close()
        self.assertTrue(win.close())                             # no turn of the event loop in between
        base.drain(4)
        self.assertEqual(self.parts(self.make(ini)), self.WHOLE)

    def test_closing_every_window_of_the_program_keeps_the_arrangement(self):
        from PySide6.QtWidgets import QApplication
        for attempt in range(4):
            ini = base.fresh(f"every{attempt}.ini")
            win = self.arranged(ini)
            QApplication.closeAllWindows()
            base.drain(4)
            self.assertFalse(win.isVisible())
            again = self.make(ini)
            self.assertEqual(self.parts(again), self.WHOLE, attempt)
            self.close(again)

    def test_a_part_that_was_closed_by_itself_stays_closed(self):
        ini = base.fresh("alone.ini")
        win = self.arranged(ini)
        win.extra_windows[0].close()
        win.docks["map"].close()
        base.drain(4)                                            # the program went on: the person closed these
        self.close(win)
        self.assertEqual(self.parts(self.make(ini)), (("video2", True, True), ("map", True, False), 1))

    def test_a_close_that_is_given_up_leaves_the_memory_going_on_as_usual(self):
        ini = base.fresh("stays.ini")
        win = self.arranged(ini)
        with mock.patch.object(win.marks, "flush", return_value=False), mock.patch.object(win.marks_actions, "confirm_close", return_value=False):
            win.extra_windows[0].close()
            self.assertFalse(win.close(), "the person stays")
        self.assertTrue(base.wait(lambda: len(base.last_of(ini)["windows"]) == 1, 10), "what is there now is written again")
        win.new_video_window()
        base.drain(4)
        self.assertTrue(base.wait(lambda: len(base.last_of(ini)["windows"]) == 2, 10))


# ---------------------------------------------------------------------------------------------------------------------------------- taking apart
@unittest.skipUnless(HAVE_QT, "needs PySide6")
class TakingApart(base.QtCase):
    def test_a_window_that_is_let_go_takes_its_keepers_along_without_an_error(self):
        from PySide6.QtWidgets import QSplitter, QTreeWidget, QVBoxLayout, QWidget

        from gazewake_qt.ui_memory import UiMemory, keep_columns, keep_splitter, keep_window
        memory = UiMemory.for_path(base.fresh("apart.ini"))
        caught: list = []

        def made():
            w = QWidget()
            split, tree = QSplitter(), QTreeWidget()
            tree.setColumnCount(3)
            split.addWidget(tree)
            split.addWidget(QWidget())
            QVBoxLayout(w).addWidget(split)
            w.keepers = (keep_window(w, memory, "p/window"), keep_splitter(split, memory, "p/split"), keep_columns(tree.header(), memory, "p/columns", (0, 1)))
            w.resize(500, 300)
            w.show()
            base.drain(4)
            return w
        with mock.patch.object(sys, "excepthook", lambda *a: caught.append(repr(a[1]))), \
                mock.patch.object(sys, "unraisablehook", lambda u: caught.append(repr(u.exc_value))):
            for closed_first in (False, True):
                w = made()
                if closed_first:
                    w.close()
                del w
                gc.collect()
                base.drain(4)
        self.assertEqual(caught, [])

    def test_a_filter_whose_own_attributes_are_gone_lets_every_event_pass(self):
        from PySide6.QtCore import QEvent, QObject
        from PySide6.QtWidgets import QWidget

        from gazewake_qt import ui_memory, viewer_memory
        widget = QWidget()
        self.keep.append(widget)
        for kind in (ui_memory.WindowKeeper, ui_memory.SplitterKeeper, ui_memory.ColumnKeeper, viewer_memory.ViewerMemory):
            bare = kind.__new__(kind)                            # what Qt can still call while it takes a window apart
            QObject.__init__(bare)
            for event in (QEvent.Type.Close, QEvent.Type.Hide, QEvent.Type.Move, QEvent.Type.MouseButtonPress):
                self.assertFalse(kind.eventFilter(bare, widget, QEvent(event)), (kind.__name__, event))


# ---------------------------------------------------------------------------------------------------------------------------------- places and folders
@unittest.skipUnless(HAVE_QT, "needs PySide6")
class PlacesAndFolders(base.QtCase):
    def test_a_tiny_remembered_place_does_not_leave_a_window_hanging_off_a_small_screen(self):
        from PySide6.QtWidgets import QVBoxLayout, QWidget

        from gazewake_qt.ui_memory import UiMemory, keep_window
        infos = base.screens_of(base.SMALL_SPEC)
        area = infos[0].available
        for i, place in enumerate(({"rect": "999999 999999 1 1", "screen": "gone"}, {"rect": "800 400 5 5", "screen": "virtual"})):
            for explicit in (True, False):
                memory = UiMemory.for_path(base.fresh(f"tiny{i}{explicit}.ini"))
                memory.put_data("p/window", place)
                w = QWidget()
                self.keep.append(w)
                if explicit:
                    w.setMinimumSize(640, 360)
                else:
                    inner = QWidget()
                    inner.setMinimumSize(640, 360)
                    layout = QVBoxLayout(w)
                    layout.setContentsMargins(0, 0, 0, 0)
                    layout.addWidget(inner)
                    layout.activate()
                self.assertTrue(keep_window(w, memory, "p/window", screens_provider=lambda: infos).restore())
                w.show()
                base.drain(4)
                outer = self.outer(w)
                self.assertGreaterEqual(w.width(), 640)
                self.assertTrue(area.contains(outer), (place, explicit, outer))

    def test_a_size_that_fits_is_not_made_larger_by_what_the_content_asks_for(self):
        from PySide6.QtWidgets import QVBoxLayout, QWidget

        from gazewake_qt.ui_memory import UiMemory, keep_window
        infos = base.screens_of(base.BIG_SPEC)
        memory = UiMemory.for_path(base.fresh("asks.ini"))
        memory.put_data("p/window", {"rect": "100 100 500 300", "screen": "virtual"})
        w = QWidget()
        self.keep.append(w)
        inner = QWidget()
        inner.setMinimumSize(900, 700)
        QVBoxLayout(w).addWidget(inner)
        w.setMinimumSize(400, 200)                               # the window may be smaller than its content asks for
        keep_window(w, memory, "p/window", screens_provider=lambda: infos).restore()
        self.assertEqual(w.geometry().getRect(), (100, 100, 500, 300))

    def test_a_remembered_folder_that_is_gone_gives_way_to_the_usual_one(self):
        from gazewake_qt.ui_memory import UiMemory
        ini = base.fresh("gone.ini")
        folder = base.fresh("was here")
        folder.mkdir()
        memory = UiMemory.for_path(ini)
        memory.remember_folder("export", str(folder / "table.csv"))
        self.assertEqual(memory.folder("export", "usual"), str(folder))
        folder.rmdir()
        self.assertEqual(UiMemory.for_path(ini).folder("export", "usual"), "usual")
        (folder.parent / folder.name).write_bytes(b"a file now")
        self.assertEqual(UiMemory.for_path(ini).folder("export", "usual"), "usual", "a file is no folder")


if __name__ == "__main__":
    unittest.main()
