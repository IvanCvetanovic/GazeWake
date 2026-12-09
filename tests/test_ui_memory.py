"""What the person changes in the desktop app is still there the next time: the shared helpers (gazewake_qt/ui_memory.py) and the memory of the viewer window
(gazewake_qt/viewer_memory.py, window.py, the panels). The study windows have their own tests.

Everything is made up while the test runs (tests/synthetic.py) and lives in a temporary folder: every window gets a settings file there (or None) and a folder for
the marks there, GAZEWAKE_HOME points there too, the street map never reaches the network or the real cache folder, and no file dialog is ever opened. The windows
are offscreen on virtual screens. Changes are made the way a person makes them (menu actions, clicks, mouse drags; a window is moved with setGeometry, as there
is no frame to drag offscreen), then the window is closed and a new one is made on the same settings file. Waits are on a condition with a limit; only where a test
shows that nothing is written, the event loop runs for a fixed time that is longer than the program (here: 40 ms) waits before it writes.
Floating panels are placed inside 800 x 800: that is the size of the headless platform's own screen, and Qt itself moves a restored floating panel onto it.

Run:   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_ui_memory.py        (without PySide6 everything here is skipped)
"""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"                     # never on a real screen
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts"))

try:
    import PySide6.QtWidgets  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False
try:
    import av  # noqa: F401
    HAVE_AV = True
except ImportError:
    HAVE_AV = False

import synthetic  # noqa: E402

STATE: dict = {}
BIG_SPEC, SMALL_SPEC = "2560x1440", "1366x768@1.5"


def setUpModule():
    tmp = tempfile.TemporaryDirectory(prefix="gw_ui_memory_", ignore_cleanup_errors=True)
    STATE["tmp"] = tmp
    root = Path(tmp.name)
    STATE["dir"] = root
    STATE["env"] = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(root / "home"), "GAZEWAKE_QT_SCREEN": BIG_SPEC})
    STATE["env"].start()
    if not HAVE_QT:
        return
    from gazewake_qt import appearance, data, map_tiles, viewer_memory
    STATE["asked_tiles"] = []
    STATE["patches"] = [mock.patch.object(map_tiles.TileLoader, "_start", lambda loader, key: STATE["asked_tiles"].append(key)),     # no network, ever
                        mock.patch.object(map_tiles, "default_cache_dir", lambda: str(root / "tiles")),
                        mock.patch.object(viewer_memory, "ARRANGEMENT_DELAY_MS", 40)]
    for p in STATE["patches"]:
        p.start()
    app = appearance.make_app()
    assert app.platformName() == "offscreen", app.platformName()
    app.setQuitOnLastWindowClosed(False)
    STATE["app"] = app
    STATE["tm"] = appearance.ThemeManager(app, "light")
    info = synthetic.build_export_zip(root / "walk.zip", seconds=40, deflate=False)
    STATE["info"], STATE["zip"] = info, str(info["path"])
    STATE["loaded"] = data.load_all(STATE["zip"])
    gpx = root / "route.gpx"
    gpx.write_bytes(synthetic.build_gpx(start_ns=(info["start_ns"] // synthetic.NS) * synthetic.NS, seconds=35))
    STATE["gpx"] = str(gpx)


def tearDownModule():
    for p in reversed(STATE.get("patches", [])):
        p.stop()
    STATE["env"].stop()
    STATE["tmp"].cleanup()


_COUNTER = [0]


def fresh(name: str) -> Path:
    _COUNTER[0] += 1
    return STATE["dir"] / f"{_COUNTER[0]:03d}_{name}"


def screens_of(spec: str):
    from gazewake_qt import screens as S
    return S.parse_screen_spec(spec, taskbar=48)


def two_screens():
    from gazewake_qt import screens as S
    return [S.ScreenInfo("A", S.Rect(0, 0, 1920, 1080), S.Rect(0, 0, 1920, 1040), 1.0, True),
            S.ScreenInfo("B", S.Rect(1920, 0, 2560, 1440), S.Rect(1920, 0, 2560, 1400), 1.0, False)]


def drain(rounds: int = 4) -> None:
    from qt_long_helpers import drain as turn
    turn(STATE["app"], rounds)


def wait(condition, seconds: float = 30.0) -> bool:
    """Run the event loop until `condition()` is true; False after `seconds` (a limit for a failure only)."""
    from PySide6.QtCore import QElapsedTimer, QEventLoop, QTimer
    clock = QElapsedTimer()
    clock.start()
    while True:
        drain(1)
        if condition():
            return True
        if clock.elapsed() > seconds * 1000:
            return False
        loop = QEventLoop()
        QTimer.singleShot(5, loop.quit)
        loop.exec()


def pause(ms: int) -> None:
    """Let the event loop run for `ms` (for the tests that nothing is written: longer than the program waits before it writes)."""
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def mouse(widget, kind: str, pos, held: bool = True) -> None:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    kinds = {"press": QEvent.Type.MouseButtonPress, "move": QEvent.Type.MouseMove, "release": QEvent.Type.MouseButtonRelease}
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    button = none if kind == "move" else left
    buttons = none if kind == "release" or not held else left
    ev = QMouseEvent(kinds[kind], QPointF(pos), QPointF(widget.mapToGlobal(pos)), button, buttons, Qt.KeyboardModifier.NoModifier)
    STATE["app"].sendEvent(widget, ev)


def drag(widget, start, dx: int, dy: int) -> None:
    from PySide6.QtCore import QPoint
    mouse(widget, "press", start)
    for step in (1, 2, 3, 4):
        mouse(widget, "move", start + QPoint(dx * step // 4, dy * step // 4))
        drain(2)
    mouse(widget, "release", start + QPoint(dx, dy))
    drain(4)


def stored_text(ini, key: str):
    from PySide6.QtCore import QSettings
    return QSettings(str(ini), QSettings.Format.IniFormat).value(key)


def last_of(ini):
    from gazewake_qt.window import LayoutSettings
    return LayoutSettings(ini).load_last()


def write_ini(ini, values: dict) -> None:
    from PySide6.QtCore import QSettings
    q = QSettings(str(ini), QSettings.Format.IniFormat)
    for key, value in values.items():
        q.setValue(key, value)
    q.sync()


@unittest.skipUnless(HAVE_QT, "needs PySide6")
class QtCase(unittest.TestCase):
    def setUp(self):
        self.app, self.tm = STATE["app"], STATE["tm"]
        self.keep: list = []
        self.addCleanup(self._close_all)

    def _close_all(self):
        for w in self.keep:
            try:
                w.close()
                w.deleteLater()
            except RuntimeError:
                pass
        self.keep.clear()
        drain(3)

    def make(self, ini, screens=None, *, rec=None, show: bool = True, start: bool = True, marks=None, open_gate: bool = True):
        """A viewer window as the program starts it (fit_to_screen, restore_startup, show) on virtual screens, with a player double."""
        from qt_long_helpers import FakePlayer
        from gazewake_qt.controller import Controller
        from gazewake_qt.window import MainWindow
        loaded = STATE["loaded"]
        rec = rec if rec is not None else loaded.rec
        ctl = Controller(rec, player=FakePlayer(rec.frame_ms, auto=True), tracks=loaded.tracks)
        win = MainWindow(rec, self.tm, settings_path=ini, controller=ctl, marks_dir=marks or str(STATE["dir"] / "marks"))
        win.setAnimated(False)
        infos = screens if screens is not None else screens_of(BIG_SPEC)
        holder = {"infos": list(infos)}
        win.screens = holder
        win.screens_provider = lambda: list(holder["infos"])
        self.keep.append(win)
        win.started = ""
        if start:
            win.fit_to_screen()
            win.started = win.restore_startup()
        if show:
            win.show()
            drain(6)
            if ini is not None and open_gate:
                self.assertTrue(wait(lambda: win.keeping.is_open), "the window settled")
            drain(3)
        return win

    def close(self, win) -> None:
        self.assertTrue(win.close())
        drain(4)

    def fresh_record(self):
        """A recording of its own, for the tests that attach a route to it."""
        from gazewake_qt import data
        return data.load(STATE["zip"])

    def with_route(self, win) -> None:
        self.assertTrue(win.open_gpx(STATE["gpx"]))
        self.assertTrue(wait(lambda: not win.map_panel.busy))
        self.assertIsNotNone(win.map_panel.view.clean)
        drain(4)

    def outer(self, widget):
        from gazewake_qt import screens as S
        from gazewake_qt.window import margins_of
        g = widget.geometry()
        return S.inflate(S.Rect(g.x(), g.y(), g.width(), g.height()), margins_of(widget))

    def picture(self, win) -> dict:
        """What the person sees of the arrangement."""
        docks = {key: (d.width(), d.height()) for key, d in win.docks.items() if d.isVisible() and not d.visibleRegion().isEmpty()}
        floating = {key: d.geometry().getRect() for key, d in win.docks.items() if d.isFloating() and d.isVisible()}
        return {"snapshot": win.layout_snapshot(), "sizes": docks, "floating": floating, "toolbar": win.toolbar.isVisible(), "mode": win._layout_mode,
                "window": win.geometry().getRect(), "maximized": win.isMaximized(), "videos": [w.geometry().getRect() for w in win.extra_windows]}

    def tab_bar_with(self, win, title: str):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QTabBar
        for bar in win.findChildren(QTabBar, options=Qt.FindChildOption.FindDirectChildrenOnly):
            texts = [bar.tabText(i) for i in range(bar.count())]
            if not bar.isHidden() and title in texts:
                return bar, texts.index(title)
        self.fail(f"no tab bar with {title}")

    def click_tab(self, win, title: str) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        bar, i = self.tab_bar_with(win, title)
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, bar.tabRect(i).center())
        drain(4)

    def drag_border(self, win, dx: int = 90) -> None:
        """Drag the border between the signals list and the scene video with the mouse."""
        from PySide6.QtCore import QPoint
        left, right = win.docks["signals"], win.docks["video"]
        left_geo = left.geometry() if left.x() >= 0 else win.docks["marks"].geometry()
        x = (left_geo.right() + right.geometry().x()) // 2 + 1
        before = right.width()
        drag(win, QPoint(x, right.geometry().center().y()), dx, 0)
        self.assertNotEqual(right.width(), before, "the border moved")


# ---------------------------------------------------------------------------------------------------------------------------------- the helpers
class Helpers(QtCase):
    def test_typed_reads_give_back_what_was_put_and_the_default_for_everything_else(self):
        from gazewake_qt.ui_memory import UiMemory
        ini = fresh("types.ini")
        m = UiMemory.for_path(ini)
        m.put("a/flag", True)
        m.put("a/number", 3)
        m.put("a/text", "excel")
        m.put_data("a/list", ["x", "y,z", "\u00e4"])
        again = UiMemory.for_path(ini)
        self.assertEqual((again.get_bool("a/flag"), again.get_int("a/number", 0, 0, 9), again.get_choice("a/text", ("excel", "standard")),
                          again.get_data("a/list", kind=list)), (True, 3, "excel", ["x", "y,z", "\u00e4"]))
        self.assertEqual(again.get_int("a/number", 7, 4, 9), 7, "out of range")
        self.assertEqual(again.get_choice("a/text", ("one",), "one"), "one")
        self.assertIsNone(again.get_data("a/list", kind=dict))
        with self.assertRaises(TypeError):
            m.put("a/bad", 1.5)
        for i, junk in enumerate(("banana", "", "1.5", "[1, 2]", '{"v": 2, "d": []}', '{"v": "1", "d": []}', '{"d": []}', "[" * 100_000, "x" * 500_000)):
            write_ini(ini, {f"ui/b/{i}": junk})
            bad = UiMemory.for_path(ini)
            self.assertIsNone(bad.get_bool(f"b/{i}", None), junk[:20])
            self.assertEqual(bad.get_int(f"b/{i}", 5, 0, 9), 5, junk[:20])
            self.assertIsNone(bad.get_data(f"b/{i}"), junk[:20])
        path = fresh("odd.ini")                                          # values that Qt reads as a rectangle, a list, nothing at all
        path.write_text('[ui]\nc\\1=@Rect(1 2 3 4)\nc\\2=1, 2, 3\nc\\3=@Variant(garbage)\nc\\4=@Invalid()\n', encoding="utf-8")
        odd = UiMemory.for_path(path)
        for i in "1234":
            name = f"c/{i}"
            self.assertEqual((odd.get_bool(name, False), odd.get_int(name, 1, 0, 9), odd.get_text(name, "d"), odd.get_choice(name, ("x",), "x"),
                              odd.get_data(name)), (False, 1, "d", "x", None), i)

    def test_without_a_settings_file_nothing_is_stored(self):
        from gazewake_qt.ui_memory import UiMemory
        for m in (UiMemory(), UiMemory.for_path(None), UiMemory.for_path("")):
            self.assertFalse(m.stores)
            m.put("x", True)
            m.put_data("y", [1])
            m.remember_folder("z", str(STATE["dir"] / "f.csv"))
            m.forget("x")
            self.assertEqual((m.get_bool("x", False), m.get_data("y"), m.folder("z", "d"), m.raw("layout/state", 5)), (False, None, "d", 5))

    def test_the_folder_of_a_file_chooser_is_kept_and_never_one_on_a_network(self):
        from gazewake_qt.ui_memory import UiMemory
        ini = fresh("folders.ini")
        m = UiMemory.for_path(ini)
        chosen = STATE["dir"] / "somewhere" / "table.csv"
        chosen.parent.mkdir(exist_ok=True)                           # (a folder that is gone is not offered: tests/test_ui_memory_review.py)
        m.remember_folder("export", str(chosen))
        self.assertEqual(UiMemory.for_path(ini).folder("export", "start"), str(chosen.parent))
        m.remember_folder("files", str(chosen.parent), is_folder=True)
        self.assertEqual(m.folder("files"), str(chosen.parent))
        for bad in ("\\\\server\\share\\table.csv", "//server/share/table.csv", "table.csv", "", None, 5):
            m.remember_folder("export", bad)
            self.assertEqual(m.folder("export", "start"), str(chosen.parent), repr(bad))
        write_ini(ini, {"ui/folders/export": "\\\\server\\share"})
        self.assertEqual(UiMemory.for_path(ini).folder("export", "start"), "start", "a network folder in the file is not offered")

    def dialog(self, memory, name="dialogs/one"):
        from PySide6.QtWidgets import QDialog
        from gazewake_qt.ui_memory import keep_window
        d = QDialog()
        d.resize(400, 300)
        self.keep.append(d)
        keeper = keep_window(d, memory, name, place=False)
        restored = keeper.restore()
        d.show()
        self.assertTrue(wait(lambda: keeper.ready))
        return d, restored

    def test_a_dialog_keeps_its_size_and_a_size_that_was_only_cut_is_not_written(self):
        from gazewake_qt.ui_memory import UiMemory
        ini = fresh("dialog.ini")
        m = UiMemory.for_path(ini)
        d, restored = self.dialog(m)
        self.assertFalse(restored)
        d.accept()
        drain()
        self.assertIsNone(m.get_data("dialogs/one"), "nothing changed: nothing written")
        d, _ = self.dialog(m)
        d.resize(633, 411)
        d.accept()                                                       # a dialog that is accepted is hidden, not closed
        drain()
        d, restored = self.dialog(UiMemory.for_path(ini))
        self.assertTrue(restored)
        self.assertEqual((d.width(), d.height()), (633, 411))
        d.resize(701, 455)
        self.assertTrue(wait(lambda: m.get_data("dialogs/one") == {"size": [701, 455]}), "written a moment later, while the dialog is open")
        d.close()
        m.put_data("dialogs/one", {"size": [5000, 4000]})
        d, restored = self.dialog(m)
        self.assertTrue(restored)
        self.assertLessEqual(d.width(), 2560)
        self.assertLessEqual(d.height(), 1392)
        d.close()
        drain()
        self.assertEqual(m.get_data("dialogs/one"), {"size": [5000, 4000]}, "cut to this screen, kept for the larger one")
        for junk in ({"size": [0, 5]}, {"size": ["a", 1]}, {"size": [True, True]}, {"size": 7}, {}, [1, 2], "x"):
            m.put_data("dialogs/one", junk)
            d, restored = self.dialog(m)
            self.assertFalse(restored, junk)
            self.assertEqual((d.width(), d.height()), (400, 300))
            d.close()

    def test_a_window_keeps_its_place_comes_back_on_a_screen_and_maximised(self):
        from PySide6.QtWidgets import QWidget
        from gazewake_qt import screens as S
        from gazewake_qt.ui_memory import UiMemory, keep_window
        ini = fresh("window.ini")
        m = UiMemory.for_path(ini)

        def window(infos, show=True):
            w = QWidget()
            w.setGeometry(100, 100, 500, 400)
            self.keep.append(w)
            keeper = keep_window(w, m, "study/window", screens_provider=lambda: infos)
            done = keeper.restore()
            if show:
                w.show()
                self.assertTrue(wait(lambda: keeper.ready))
            return w, done
        w, done = window(two_screens())
        self.assertFalse(done)
        w.setGeometry(2200, 200, 900, 700)
        w.close()
        drain()
        w, done = window(two_screens())
        self.assertTrue(done)
        self.assertEqual(w.geometry().getRect(), (2200, 200, 900, 700))
        w.close()
        one = [two_screens()[0]]
        w, done = window(one)
        self.assertTrue(one[0].available.contains(S.Rect(*w.geometry().getRect())), "the second screen is gone")
        w.close()
        drain()
        w, _ = window(two_screens())
        self.assertEqual(w.geometry().getRect(), (2200, 200, 900, 700), "showing it on one screen did not replace the place on the other")
        w.showMaximized()
        drain(6)
        w.close()
        w, done = window(two_screens())
        self.assertTrue(w.isMaximized())
        w.close()
        m.put_data("study/window", {"rect": "999999 999999 600 500", "screen": "gone"})
        w, done = window(one)
        self.assertTrue(done)
        self.assertTrue(one[0].available.contains(S.Rect(*w.geometry().getRect())))
        for junk in ({"rect": "1 2 0 5"}, {"rect": "x"}, {"rect": 5}, {}, [], "rect"):
            m.put_data("study/window", junk)
            w2, done = window(one, show=False)
            self.assertFalse(done, junk)
            self.assertEqual(w2.geometry().getRect(), (100, 100, 500, 400))

    def split_and_table(self, memory):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QStandardItemModel
        from PySide6.QtWidgets import QSplitter, QTableView, QVBoxLayout, QWidget
        from gazewake_qt.ui_memory import keep_columns, keep_splitter
        host = QWidget()
        lay = QVBoxLayout(host)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(QWidget())
        table = QTableView()
        model = QStandardItemModel(2, 4, table)
        table.setModel(model)
        split.addWidget(table)
        lay.addWidget(split)
        split.setSizes([300, 500])
        for c in range(4):
            table.setColumnWidth(c, 80)
        s = keep_splitter(split, memory, "study/split")
        c = keep_columns(table.horizontalHeader(), memory, "study/columns", (0, 1, 2))
        host.resize(820, 400)
        self.keep.append(host)
        host.show()
        drain(5)
        return host, split, table, s, c

    def test_splitter_sizes_and_column_widths_are_kept_after_a_drag_and_only_then(self):
        from PySide6.QtCore import QPoint
        from gazewake_qt.ui_memory import UiMemory
        ini = fresh("split.ini")
        m = UiMemory.for_path(ini)
        host, split, table, s, c = self.split_and_table(m)
        split.setSizes([200, 600])
        table.setColumnWidth(1, 150)                                     # the program's own widths and sizes are not kept
        drain()
        host.close()
        self.assertIsNone(m.get_data("study/split"))
        self.assertIsNone(m.get_data("study/columns"))
        host, split, table, s, c = self.split_and_table(m)
        handle = split.handle(1)
        drag(handle, handle.rect().center(), 110, 0)
        header = table.horizontalHeader()
        border = QPoint(header.sectionViewportPosition(0) + header.sectionSize(0) - 2, header.height() // 2)
        drag(header.viewport(), border, 60, 0)
        sizes, width = split.sizes(), table.columnWidth(0)
        self.assertGreater(width, 120)
        host.close()                                                     # the drag of the splitter is still waiting: closing writes it
        drain()
        self.assertEqual(m.get_data("study/split"), sizes)
        self.assertEqual(m.get_data("study/columns"), {"0": width}, "only the column that the person dragged")
        host, split, table, s, c = self.split_and_table(UiMemory.for_path(ini))
        self.assertEqual(split.sizes(), sizes)
        self.assertEqual([table.columnWidth(i) for i in range(3)], [width, 80, 80])
        table.setColumnWidth(0, 40)
        c.apply()
        self.assertEqual(table.columnWidth(0), width, "again after the program set its own widths")
        host.close()
        for junk_split, junk_cols in (([0, 0], {"0": 0}), ([-5, 10], {"0": 10 ** 9}), ([1], {"9": 50}), (["a", "b"], {"0": "wide"}), ({"a": 1}, [1])):
            m.put_data("study/split", junk_split)
            m.put_data("study/columns", junk_cols)
            host, split, table, s, c = self.split_and_table(m)
            self.assertTrue(all(v > 0 for v in split.sizes()), junk_split)
            self.assertEqual(table.columnWidth(0), 80, junk_cols)
            host.close()


# ---------------------------------------------------------------------------------------------------------------------------------- the arrangement
class Arrangement(QtCase):
    def change_everything(self, win):
        """What a person does to the arrangement."""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        win.docks["map"].toggleViewAction().trigger()                   # View menu: the map goes
        drain()
        self.click_tab(win, "Marks")                                     # the tab in front
        self.drag_border(win)
        QTest.mouseClick(win.docks["playback"].titleBarWidget().float_btn, Qt.MouseButton.LeftButton)      # the playback bar floats
        drain()
        win.docks["playback"].setGeometry(60, 600, 700, 110)
        win.act_video2.trigger()                                         # the second scene video, floating
        drain()
        win.docks["video2"].setGeometry(200, 150, 480, 360)
        win.act_window.trigger()                                         # and a video window of its own
        drain()
        win.extra_windows[0].setGeometry(400, 300, 640, 480)
        win.toolbar.toggleViewAction().trigger()
        win.setGeometry(220, 140, 1600, 1100)
        drain(6)

    def test_everything_the_person_does_to_the_panels_and_windows_comes_back(self):
        ini = fresh("all.ini")
        win = self.make(ini)
        self.assertEqual(win.started, "")
        self.change_everything(win)
        seen = self.picture(win)
        self.assertFalse(seen["snapshot"]["map"]["visible"])
        self.assertTrue(seen["snapshot"]["playback"]["floating"] and seen["snapshot"]["video2"]["floating"])
        self.assertFalse(seen["toolbar"])
        self.close(win)
        again = self.make(ini)
        self.assertEqual(again.started, "last")
        back = self.picture(again)
        for what in seen:
            self.assertEqual(back[what], seen[what], what)
        self.assertTrue(again.docks["marks"].visibleRegion().boundingRect().width() > 0 and again.docks["signals"].visibleRegion().isEmpty(), "Marks in front")
        self.assertIsNone(again.settings.load_layout(), "no saved layout was made: that is the person's own favourite")
        self.close(again)
        third = self.make(ini)
        self.assertEqual(self.picture(third), seen, "and again, after a start that changed nothing")

    def test_each_change_alone_is_kept(self):
        steps = {"hide": lambda w: w.docks["video"].titleBarWidget().close_btn.click(),
                 "tab": lambda w: self.click_tab(w, "Marks"),
                 "border": self.drag_border,
                 "float": lambda w: (w.docks["signals"].titleBarWidget().float_btn.click(), w.docks["signals"].setGeometry(90, 110, 320, 420)),
                 "toolbar": lambda w: w.toolbar.toggleViewAction().trigger(),
                 "second video": lambda w: (w.act_video2.trigger(), w.docks["video2"].setGeometry(120, 140, 500, 380)),
                 "video window": lambda w: w.act_window.trigger(),
                 "move": lambda w: w.move(w.x() + 33, w.y() + 21),
                 "size": lambda w: w.resize(w.width() - 120, w.height() + 60),
                 "maximise": lambda w: w.showMaximized()}
        for name, step in steps.items():
            with self.subTest(change=name):
                ini = fresh("each.ini")
                win = self.make(ini)
                step(win)
                drain(8)
                seen = self.picture(win)
                self.close(win)
                again = self.make(ini)
                self.assertEqual(again.started, "last")
                self.assertEqual(self.picture(again), seen)
                self.close(again)

    def test_it_is_written_a_moment_after_a_change_while_the_program_runs(self):
        ini = fresh("running.ini")
        win = self.make(ini)
        win.docks["map"].toggleViewAction().trigger()
        self.assertTrue(wait(lambda: last_of(ini) is not None), "written without closing: ending the program another way loses little")
        other = self.make(ini, show=False)
        self.assertEqual(other.started, "last")
        self.assertTrue(other.docks["map"].isHidden())
        first = last_of(ini)["state"]
        self.drag_border(win)
        self.assertTrue(wait(lambda: last_of(ini)["state"] != first))
        extra = win.new_video_window()
        self.assertTrue(wait(lambda: len(last_of(ini)["windows"]) == 1))
        extra.close()
        self.assertTrue(wait(lambda: len(last_of(ini)["windows"]) == 0), "a video window that the person closes is gone")

    def test_full_screen_is_not_remembered_and_changes_nothing_that_is(self):
        ini = fresh("fullscreen.ini")
        self.remembered(ini)
        before = last_of(ini)
        win = self.make(ini)
        seen = self.picture(win)
        win.act_fullscreen.trigger()
        drain(6)
        self.assertTrue(win.isFullScreen())
        pause(150)
        self.close(win)
        self.assertEqual(last_of(ini), before)
        again = self.make(ini)
        self.assertFalse(again.isFullScreen())
        self.assertEqual(self.picture(again), seen)

    def test_a_maximised_window_comes_back_maximised_with_its_panels(self):
        ini = fresh("maxed.ini")
        win = self.make(ini)
        win.showMaximized()
        drain(8)
        self.assertTrue(win.isMaximized())
        normal = win.normalGeometry().getRect()
        self.drag_border(win, 50)
        seen = self.picture(win)
        self.close(win)
        again = self.make(ini)
        self.assertTrue(again.isMaximized())
        self.assertEqual(again.normalGeometry().getRect(), normal)
        self.assertEqual(self.picture(again)["sizes"], seen["sizes"])

    def test_minimised_at_the_end_keeps_what_was_changed(self):
        ini = fresh("minimised.ini")
        win = self.make(ini)
        win.docks["map"].toggleViewAction().trigger()
        win.showMinimized()
        drain()
        self.close(win)
        again = self.make(ini)
        self.assertTrue(again.docks["map"].isHidden())
        self.assertFalse(again.isMinimized())

    def remembered(self, ini):
        """A settings file with a remembered arrangement that differs from the default in several ways."""
        win = self.make(ini)
        win.docks["map"].toggleViewAction().trigger()
        self.drag_border(win)
        win.setGeometry(200, 100, 1700, 1150)
        drain()
        self.close(win)
        return ini.read_bytes()

    def test_a_start_writes_nothing_by_itself(self):
        ini = fresh("quiet.ini")
        self.remembered(ini)
        before = stored_text(ini, "ui/viewer/arrangement")
        for case in ("settled and waited", "closed at once after show", "never shown", "built only"):
            with self.subTest(case=case):
                if case == "settled and waited":
                    win = self.make(ini)
                    pause(200)
                elif case == "closed at once after show":
                    win = self.make(ini, show=False)
                    win.show()                                           # as the study window closes a viewer that finished after all: no turn of the event loop
                    self.assertFalse(win.keeping.is_open)
                elif case == "never shown":
                    win = self.make(ini, show=False)
                    win.docks["video"].hide()
                    win.reset_layout()
                else:
                    win = self.make(ini, show=False, start=False)        # a default arrangement
                win.close()
                drain()
                pause(100)
                self.assertEqual(stored_text(ini, "ui/viewer/arrangement"), before)

    def test_a_default_window_that_was_never_restored_does_not_replace_the_arrangement_unless_changed(self):
        ini = fresh("default-open.ini")
        self.remembered(ini)
        before = stored_text(ini, "ui/viewer/arrangement")
        win = self.make(ini, start=False)                                # (a tool that shows the window without the start path)
        pause(150)
        self.close(win)
        self.assertEqual(stored_text(ini, "ui/viewer/arrangement"), before)

    def test_a_first_start_that_changes_nothing_remembers_no_arrangement(self):
        ini = fresh("first.ini")
        win = self.make(ini)
        pause(150)
        self.close(win)
        self.assertIsNone(last_of(ini))
        self.assertEqual(self.make(ini).started, "window", "the place saved at close, as before")

    def test_closing_does_not_keep_what_closing_does_to_the_floating_panels_and_video_windows(self):
        ini = fresh("closing.ini")
        win = self.make(ini)
        win.act_video2.trigger()
        win.act_window.trigger()
        drain()
        self.close(win)
        pause(150)
        record = last_of(ini)
        self.assertEqual(len(record["windows"]), 1)
        again = self.make(ini)
        self.assertTrue(again.docks["video2"].isFloating() and again.docks["video2"].isVisible())
        self.assertEqual(len(again.extra_windows), 1)

    def test_reset_layout_is_what_is_then_remembered_on_every_screen(self):
        ini = fresh("reset.ini")
        self.remembered(ini)
        win = self.make(ini)
        win.act_reset.trigger()
        self.assertEqual(last_of(ini)["kind"], "default", "at once")
        drain(6)
        self.assertEqual(last_of(ini)["kind"], "default")
        default = win.layout_snapshot()
        self.assertTrue(default["map"]["visible"])
        self.close(win)
        again = self.make(ini)
        self.assertEqual(again.started, "last")
        self.assertEqual(again.layout_snapshot(), default)
        plain = self.make(fresh("plain.ini"), start=False)
        self.assertEqual(self.picture(again)["snapshot"], plain.layout_snapshot())
        again.move(again.x() + 10, again.y())                            # only the place: still "the default"
        drain()
        self.close(again)
        self.assertEqual(last_of(ini)["kind"], "default")
        small = self.make(ini, screens_of(SMALL_SPEC))
        self.assertEqual(small._layout_mode, "compact", "the default of THIS screen")
        self.assertTrue(small.layout_fits(screens_of(SMALL_SPEC)[0].available))
        self.close(small)
        big = self.make(ini)
        self.assertEqual(big._layout_mode, "standard")
        self.drag_border(big)
        self.close(big)
        self.assertEqual(last_of(ini)["kind"], "saved", "a change after the reset is an arrangement of the person's own")

    def test_a_layout_choice_of_the_view_menu_comes_back(self):
        ini = fresh("choice.ini")
        win = self.make(ini)
        win.layout_choice_actions["compact"].trigger()
        drain(6)
        self.close(win)
        again = self.make(ini)
        self.assertEqual((again._layout_choice, again._layout_mode, again.toolbar.isVisible()), ("compact", "compact", False))

    def test_the_saved_layout_stays_a_favourite_apart_from_what_was_used_last(self):
        ini = fresh("favourite.ini")
        win = self.make(ini)
        win.docks["map"].toggleViewAction().trigger()
        drain()
        win.act_save.trigger()
        favourite = bytes(stored_text(ini, "layout/state"))
        saved = win.layout_snapshot()
        win.docks["map"].toggleViewAction().trigger()
        win.docks["signals"].titleBarWidget().close_btn.click()
        drain()
        used = win.layout_snapshot()
        self.close(win)
        again = self.make(ini)
        self.assertEqual((again.started, again.layout_snapshot()), ("last", used))
        self.assertEqual(bytes(stored_text(ini, "layout/state")), favourite, "never written by itself")
        again.act_restore.trigger()
        self.assertEqual(last_of(ini)["state"], bytes(again.saveState(1)), "what was restored is at once what is remembered")
        drain(6)
        self.assertEqual(again.layout_snapshot(), saved)
        self.close(again)
        third = self.make(ini)
        self.assertEqual(third.layout_snapshot(), saved)
        self.assertEqual(bytes(stored_text(ini, "layout/state")), favourite)

    def test_an_arrangement_of_a_large_screen_on_a_small_one_is_compact_there_and_kept_for_the_large_one(self):
        ini = fresh("large-small.ini")
        self.remembered(ini)
        large = last_of(ini)
        small = screens_of(SMALL_SPEC)
        win = self.make(ini, small)
        self.assertEqual((win.started, win._layout_mode), ("last", "compact"))
        self.assertTrue(small[0].available.contains(self.outer(win)))
        self.assertTrue(win.layout_fits(small[0].available))
        pause(150)
        self.close(win)
        self.assertEqual(last_of(ini), large, "a start on a small screen replaces nothing")
        win = self.make(ini, small)
        win.move(win.x(), win.y() + 3)
        drain()
        self.close(win)
        moved = last_of(ini)
        self.assertEqual((moved["state"], moved["mode"]), (large["state"], large["mode"]), "a moved window: the panels of the large screen are kept")
        self.assertNotEqual(moved["place"], large["place"])
        big = self.make(ini)
        self.assertEqual(big._layout_mode, "standard")
        self.assertTrue(big.docks["map"].isHidden())
        self.close(big)
        win = self.make(ini, small)
        win.docks["video2"].toggleViewAction().trigger()                 # the person changes the panels on the small screen: that counts
        drain(6)
        self.close(win)
        self.assertEqual(last_of(ini)["mode"], "compact")
        self.assertNotEqual(last_of(ini)["state"], large["state"])

    def test_a_favourite_that_does_not_fit_is_not_turned_into_what_was_used_last(self):
        ini = fresh("favourite-small.ini")
        win = self.make(ini, start=False)
        win.act_save.trigger()
        from PySide6.QtCore import QSettings
        self.close(win)
        q = QSettings(str(ini), QSettings.Format.IniFormat)
        q.remove("ui")
        q.sync()
        small = self.make(ini, screens_of(SMALL_SPEC))
        self.assertEqual((small.started, small._layout_mode), ("layout", "compact"))
        small.move(small.x(), small.y() + 2)
        drain()
        self.close(small)
        self.assertIsNone(last_of(ini))
        self.assertEqual(self.make(ini).started, "layout", "the large screen gets the favourite again")

    def test_a_maximised_arrangement_of_a_large_screen_on_a_small_one_gets_the_compact_layout(self):
        ini = fresh("maxed-small.ini")
        win = self.make(ini)
        win.showMaximized()
        drain(8)
        self.close(win)
        small = self.make(ini, screens_of(SMALL_SPEC), show=False)
        self.assertEqual(small._layout_mode, "compact")
        self.assertTrue(small.isMaximized())

    def test_a_screen_that_changes_while_the_program_runs_does_not_replace_the_arrangement(self):
        ini = fresh("screens-change.ini")
        self.remembered(ini)
        before = last_of(ini)
        win = self.make(ini)
        win.screens["infos"] = screens_of(SMALL_SPEC)
        win._screen_check()
        drain(6)
        pause(150)
        self.assertEqual(win._layout_mode, "compact")
        self.close(win)
        self.assertEqual(last_of(ini), before)

    def test_a_panel_that_the_program_shows_for_a_route_stays_hidden_for_the_next_start(self):
        ini = fresh("route-shows.ini")
        win = self.make(ini)
        win.docks["map"].toggleViewAction().trigger()
        drain()
        self.close(win)
        before = last_of(ini)
        win = self.make(ini, rec=self.fresh_record())
        self.assertTrue(win.docks["map"].isHidden())
        self.with_route(win)                                             # as the study window and --gpx do it
        self.assertFalse(win.docks["map"].isHidden(), "the map is shown for the route, as before")
        pause(150)
        win.move(win.x() + 7, win.y())
        drain()
        self.close(win)
        self.assertEqual(last_of(ini)["state"], before["state"])
        win = self.make(ini, rec=self.fresh_record(), open_gate=False, show=False)
        win.show()
        self.assertTrue(win.open_gpx(STATE["gpx"]))                      # at once, as the study window does it, before the window has settled
        self.assertTrue(wait(lambda: win.keeping.is_open and not win.map_panel.busy))
        drain(4)
        win.move(win.x(), win.y() + 9)
        drain()
        self.close(win)
        self.assertEqual(last_of(ini)["state"], before["state"])
        win = self.make(ini, rec=self.fresh_record())
        self.assertTrue(win.docks["map"].isHidden())
        with mock.patch("gazewake_qt.map_panel.ask_for_gpx", lambda parent=None, folder="": ""):
            win.act_open_gpx.trigger()                                   # the person asks for the map
        drain()
        self.close(win)
        self.assertFalse(self.make(ini).docks["map"].isHidden())

    def test_of_two_windows_the_one_changed_last_wins(self):
        ini = fresh("two.ini")
        first = self.make(ini)
        second = self.make(ini)
        first.docks["map"].toggleViewAction().trigger()
        self.assertTrue(wait(lambda: last_of(ini) is not None))
        mine = last_of(ini)["state"]
        second.docks["signals"].titleBarWidget().close_btn.click()
        self.assertTrue(wait(lambda: last_of(ini)["state"] != mine))
        newest = last_of(ini)
        self.close(first)                                                # closed later, but changed earlier
        self.assertEqual(last_of(ini), newest)
        self.close(second)
        self.assertEqual(last_of(ini), newest)

    def test_all_panels_hidden_come_back_from_the_menus(self):
        ini = fresh("hidden.ini")
        win = self.make(ini)
        for d in win.docks.values():
            if not d.isHidden():
                d.toggleViewAction().trigger()
        win.toolbar.toggleViewAction().trigger()
        drain()
        self.assertTrue(all(d.isHidden() for d in win.docks.values()))
        self.close(win)
        again = self.make(ini)
        self.assertTrue(all(d.isHidden() for d in again.docks.values()))
        self.assertTrue(again.menuBar().isVisible() and again.centralWidget().isVisible())
        for key, d in again.docks.items():
            self.assertIn(d.toggleViewAction(), again.menu_view.actions(), key)
        again.docks["video"].toggleViewAction().trigger()
        drain()
        self.assertTrue(again.docks["video"].isVisible())
        again.act_reset.trigger()
        drain()
        self.assertTrue(again.docks["timeline"].isVisible() and again.toolbar.isVisible())

    def test_nothing_remembered_leaves_a_window_off_every_screen(self):
        from gazewake_qt import screens as S
        ini = fresh("off.ini")
        win = self.make(ini, two_screens())
        win.setGeometry(2100, 120, 1480, 940)                            # all of it on the second screen
        win.act_video2.trigger()
        drain()
        win.docks["video2"].setGeometry(3300, 300, 520, 420)
        win.act_window.trigger()
        drain()
        win.extra_windows[0].setGeometry(3000, 500, 760, 580)
        win.docks["map"].titleBarWidget().float_btn.click()
        drain()
        win.docks["map"].setGeometry(3500, 600, 400, 380)
        drain()
        win.docks["map"].toggleViewAction().trigger()                    # floating AND hidden, on the screen that will be gone
        drain()
        self.close(win)
        one = [two_screens()[0]]
        again = self.make(ini, one)
        area = one[0].available
        self.assertEqual(again.started, "last")
        self.assertTrue(area.contains(self.outer(again)), self.outer(again))
        self.assertTrue(area.contains(self.outer(again.extra_windows[0])), self.outer(again.extra_windows[0]))
        d = again.docks["video2"]
        self.assertTrue(S.title_bar_usable(S.Rect(*d.geometry().getRect()), one, title_h=24), d.geometry())
        again.docks["map"].toggleViewAction().trigger()
        drain(6)
        m = again.docks["map"]
        self.assertTrue(m.isVisible())
        self.assertTrue(S.title_bar_usable(S.Rect(*m.geometry().getRect()), one, title_h=24), m.geometry())
        self.close(again)
        # one screen that begins far to the right: where the headless platform puts the floating panels is outside it, so only the program's own rule can help
        right = [S.ScreenInfo("C", S.Rect(1000, 0, 1920, 1080), S.Rect(1000, 0, 1920, 1040), 1.0, True)]
        last = self.make(ini, right)
        for key in ("video2", "map"):
            d = last.docks[key]
            if d.isHidden():
                d.toggleViewAction().trigger()
        drain(6)
        for key in ("video2", "map"):
            d = last.docks[key]
            self.assertTrue(d.isFloating() and d.isVisible(), key)
            self.assertTrue(S.title_bar_usable(S.Rect(*d.geometry().getRect()), right, title_h=24), (key, d.geometry()))
        self.assertTrue(right[0].available.contains(self.outer(last)))

    def test_a_made_up_record_far_from_every_screen_comes_onto_one(self):
        ini = fresh("far.ini")
        self.remembered(ini)
        from gazewake_qt.window import LayoutSettings
        from gazewake_qt import screens as S
        settings = LayoutSettings(ini)
        record = settings.load_last()
        far = {"rect": S.Rect(90_000, -70_000, 9000, 7000), "screen": "gone", "screen_geometry": S.Rect(90_000, -70_000, 100, 100), "maximized": False,
               "dpr": 1.0}
        record["place"], record["windows"] = far, [far] * 20
        settings.save_last(record)
        win = self.make(ini)
        area = screens_of(BIG_SPEC)[0].available
        self.assertTrue(area.contains(self.outer(win)))
        self.assertEqual(len(win.extra_windows), 8)
        self.assertTrue(all(area.contains(self.outer(w)) for w in win.extra_windows))

    def test_an_arrangement_of_an_older_version_of_the_panels_is_restored_and_a_newer_one_is_left_alone(self):
        import gazewake_qt.window as W
        ini = fresh("versions.ini")
        win = self.make(ini)
        win.docks["map"].toggleViewAction().trigger()
        drain()
        self.close(win)
        record = last_of(ini)
        with mock.patch.object(W, "STATE_VERSION", 2):                   # this program is newer than the one that wrote the arrangement
            newer = self.make(ini)
            self.assertEqual(newer.started, "last")
            self.assertTrue(newer.docks["map"].isHidden())
            self.close(newer)
            self.assertEqual(last_of(ini), record)
        settings = W.LayoutSettings(ini)
        settings.save_last(dict(record, state_version=2))                # written by a newer program
        raw = stored_text(ini, "ui/viewer/arrangement")
        old = self.make(ini)
        self.assertNotEqual(old.started, "last")
        self.assertFalse(old.docks["map"].isHidden())
        pause(150)
        old.move(old.x() + 5, old.y())                                   # only the window: the newer program's panels are not given up for that
        drain()
        self.close(old)
        self.assertEqual(stored_text(ini, "ui/viewer/arrangement"), raw, "it stays for the newer program until the person changes the panels here")
        old = self.make(ini)
        old.docks["signals"].titleBarWidget().close_btn.click()
        drain()
        self.close(old)
        self.assertEqual(last_of(ini)["state_version"], 1)
        self.assertTrue(self.make(ini).docks["signals"].isHidden())

    def test_an_arrangement_with_other_panels_than_this_program_has_is_restored_as_far_as_it_goes(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDockWidget, QMainWindow, QWidget
        from gazewake_qt import screens as S
        from gazewake_qt.window import LayoutSettings
        for label, names in (("fewer", ["video", "timeline"]), ("more", ["video", "timeline", "signals", "map", "playback", "old_panel"]), ("none", [])):
            with self.subTest(case=label):
                other = QMainWindow()
                for name in names:
                    d = QDockWidget(name, other)
                    d.setObjectName(f"dock_{name}")
                    d.setWidget(QWidget())
                    other.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d)
                ini = fresh("panels.ini")
                LayoutSettings(ini).save_last({"kind": "saved", "mode": "standard", "state": bytes(other.saveState(1)),
                                               "place": {"rect": S.Rect(100, 100, 1500, 1100), "screen": "virtual"}, "windows": []})
                win = self.make(ini)
                self.assertTrue(screens_of(BIG_SPEC)[0].available.contains(self.outer(win)))
                for key, d in win.docks.items():
                    self.assertIn(d.toggleViewAction(), win.menu_view.actions(), key)
                if win.started == "last":
                    self.assertTrue(all(not win.docks[k].isHidden() for k in ("video", "timeline", "playback")), label)
                self.close(win)

    def test_the_position_in_the_recording_and_the_zoom_start_afresh(self):
        ini = fresh("zoom.ini")
        win = self.make(ini, rec=self.fresh_record())
        self.with_route(win)
        win.ctl.seek_frame(300)
        win.timeline.zoom(0.25, 20_000.0)
        win.map_panel.view.zoom(3.0)
        self.assertFalse(win.map_panel.view.auto_fit)
        self.close(win)
        again = self.make(ini, rec=self.fresh_record())
        self.with_route(again)
        self.assertEqual((again.ctl.target_index, again.ctl.playhead_ms), (0, float(again.rec.frame_ms[0])))
        self.assertEqual((again.timeline.v0, again.timeline.v1), (again.timeline.lo, again.timeline.hi))
        self.assertTrue(again.map_panel.view.auto_fit)


# ---------------------------------------------------------------------------------------------------------------------------------- the choices
class Choices(QtCase):
    def click(self, widget) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        drain()

    def test_gaze_ring_and_trail_come_back(self):
        ini = fresh("gaze.ini")
        win = self.make(ini)
        self.assertEqual((win.ctl.show_gaze, win.ctl.show_trail), (True, True))
        win.act_gaze.trigger()
        self.close(win)
        again = self.make(ini)
        self.assertEqual((again.ctl.show_gaze, again.ctl.show_trail, again.act_gaze.isChecked(), again.act_trail.isChecked()), (False, True, False, True))
        again.act_trail.trigger()
        again.act_gaze.trigger()
        self.close(again)
        third = self.make(ini)
        self.assertEqual((third.ctl.show_gaze, third.ctl.show_trail), (True, False))

    def test_the_speed_comes_back_from_the_chips_and_from_the_menus(self):
        ini = fresh("speed.ini")
        ways = ((0.5, lambda w: self.click(w.playback.speed_buttons[0.5])), (2.0, lambda w: w.speed_actions[2.0].trigger()),
                (0.25, lambda w: w.playback.speed_actions[0.25].trigger()), (1.0, lambda w: w.speed_actions[1.0].trigger()))
        for speed, choose in ways:
            win = self.make(ini)
            choose(win)
            self.assertEqual(win.ctl.speed, speed)
            self.close(win)
            again = self.make(ini)
            self.assertEqual(again.ctl.speed, speed)
            self.assertTrue(again.speed_actions[speed].isChecked() and again.playback.speed_buttons[speed].isChecked())
            self.assertEqual(again.playback.speed_menu_btn.text(), f"{speed:g}\u00d7")
            if speed != 1.0:
                self.assertIn(("setSpeed", speed), again.ctl.player.calls, "the player is told")
            self.close(again)

    @unittest.skipUnless(HAVE_AV, "needs PyAV (and a real clip)")
    def test_the_remembered_speed_reaches_both_real_players(self):
        import qt_long_helpers as helpers
        from gazewake_qt import data
        from gazewake_qt.ui_memory import UiMemory
        from gazewake_qt.window import MainWindow
        made = helpers.neon_like_export(fresh("clip.zip"), n_frames=60)
        rec = data.load(str(made["path"]))
        ini = fresh("players.ini")
        UiMemory.for_path(ini).put("viewer/speed", "0.25")
        for kind in ("pyav", "qtmm"):
            with self.subTest(player=kind):
                win = MainWindow(rec, self.tm, settings_path=ini, player_kind=kind, marks_dir=str(STATE["dir"] / "marks"))
                self.keep.append(win)
                self.assertEqual(win.ctl.player.kind, kind)
                win.show()
                player = win.ctl.player
                self.assertTrue(wait(lambda: win.ctl.current is not None), "the first picture")
                told = (lambda: player.core.speed) if kind == "pyav" else (lambda: player.speed)
                self.assertTrue(wait(lambda: told() == 0.25, 10), told())
                win.ctl.play()
                first = win.ctl.frame_index
                self.assertTrue(wait(lambda: win.ctl.frame_index > first + 1), "it plays")
                win.ctl.pause()
                self.assertEqual((win.ctl.speed, told(), win.speed_actions[0.25].isChecked()), (0.25, 0.25, True))
                self.close(win)

    def test_the_ticked_tracks_and_lanes_come_back_and_ids_of_other_recordings_are_kept(self):
        from gazewake_qt.viewer_memory import TICKS
        ini = fresh("ticks.ini")
        from gazewake_qt.ui_memory import UiMemory
        UiMemory.for_path(ini).put_data(TICKS, {"emp_from_another_recording": True, "gaze_pupil_left_mm": True})
        win = self.make(ini)
        rows = win.signals_panel.rows
        default = set(win.ctl.visible)
        off = "gaze_pupil_right_mm"
        on = next(t.id for t in win.ctl.tracks if t.id not in default)
        never = [t.id for t in win.ctl.tracks if t.id not in default and t.id != on]
        self.assertIn(off, default)
        for key in (off, on, "blinks"):
            self.click(rows[key])
        win.ctl.set_visible(never[0], True)                              # shown by the program, not ticked by the person: not remembered
        self.close(win)
        stored = UiMemory.for_path(ini).get_data(TICKS)
        self.assertEqual(stored, {"emp_from_another_recording": True, "gaze_pupil_left_mm": True, off: False, on: True, "blinks": False})
        again = self.make(ini)
        self.assertEqual(again.ctl.visible, (default - {off, "blinks"}) | {on})
        self.assertEqual([again.signals_panel.rows[k].isChecked() for k in (off, on, "blinks", "saccades", never[0])], [False, True, False, True, False])
        shown = [td.id for td in again.timeline.shown_tracks()]
        self.assertEqual((off in shown, on in shown, again.timeline.shown_lanes()), (False, True, ["fixations", "saccades"]))
        self.click(again.signals_panel.rows[off])
        self.close(again)
        self.assertEqual(UiMemory.for_path(ini).get_data(TICKS)["emp_from_another_recording"], True)
        self.assertIn(off, self.make(ini).ctl.visible)

    def test_a_track_that_comes_later_gets_what_was_ticked_for_it(self):
        from gazewake_qt import data
        ini = fresh("late.ini")
        win = self.make(ini, rec=self.fresh_record())
        self.with_route(win)
        self.assertNotIn(data.ROUTE_SPEED_ID, win.ctl.visible, "a new track is not shown until it is ticked")
        self.click(win.signals_panel.rows[data.ROUTE_SPEED_ID])
        self.close(win)
        again = self.make(ini, rec=self.fresh_record())
        self.with_route(again)
        self.assertIn(data.ROUTE_SPEED_ID, again.ctl.visible)
        self.assertTrue(again.signals_panel.rows[data.ROUTE_SPEED_ID].isChecked())

    def test_the_maps_choices_come_back_also_for_a_route_that_is_opened_later(self):
        ini = fresh("map.ini")
        win = self.make(ini, rec=self.fresh_record())
        self.with_route(win)
        panel = win.map_panel
        mode = panel.view.available_modes()[-1]
        self.assertNotEqual(mode, "plain")
        self.click(panel.mode_buttons[mode])
        self.click(panel.follow_btn)
        panel.act_circle.trigger()
        panel.act_grid.trigger()
        self.assertEqual((panel.view.mode, panel.view.follow, panel.view.show_circle, panel.view.show_grid), (mode, True, True, False))
        self.close(win)
        empty = self.make(ini, rec=self.fresh_record())                  # a recording without a route: nothing is forgotten
        self.assertEqual((empty.map_panel.act_circle.isChecked(), empty.map_panel.act_grid.isChecked(), empty.map_panel.act_follow.isChecked()), (True, False, False))
        self.close(empty)
        again = self.make(ini, rec=self.fresh_record())
        self.with_route(again)
        p = again.map_panel
        self.assertEqual((p.view.mode, p.view.follow, p.view.show_circle, p.view.show_grid), (mode, True, True, False))
        self.assertTrue(p.mode_buttons[mode].isChecked() and p.act_follow.isChecked() and p.act_circle.isChecked() and not p.act_grid.isChecked())
        self.assertTrue(p.view.auto_fit, "the whole route is in view, at the scale of the map's size now")
        fitted = p.view.fit_scale
        p.view.zoom(4.0)                                                 # from here on the position is followed
        self.assertAlmostEqual(p.view.view.scale, fitted * 4.0, delta=fitted * 0.01)
        self.click(p.fit_btn)                                            # the person looks at the whole route: following ends, and that is kept
        self.assertFalse(p.view.follow)
        self.click(p.mode_buttons["plain"])
        self.close(again)
        third = self.make(ini, rec=self.fresh_record())
        self.with_route(third)
        self.assertEqual((third.map_panel.view.mode, third.map_panel.view.follow), ("plain", False))
        third.map_panel.act_recentre.trigger()
        self.close(third)
        fourth = self.make(ini, rec=self.fresh_record())
        self.with_route(fourth)
        self.assertTrue(fourth.map_panel.view.follow)
        fourth.map_panel.view.pan(25, 0)                                 # a drag of the map ends the following
        self.close(fourth)
        fifth = self.make(ini, rec=self.fresh_record())
        self.with_route(fifth)
        self.assertFalse(fifth.map_panel.view.follow)

    def test_the_street_map_switch_comes_back(self):
        ini = fresh("street.ini")
        win = self.make(ini)
        win.map_panel.act_tiles.trigger()
        self.close(win)
        again = self.make(ini)
        self.assertTrue(again.map_panel.act_tiles.isChecked())
        self.assertEqual(stored_text(ini, "map/street_map") in (True, "true"), True, "under its old name")

    def test_the_sizes_in_the_marks_panel_come_back(self):
        from PySide6.QtCore import QPoint
        ini = fresh("marks.ini")
        win = self.make(ini)
        self.click_tab(win, "Marks")
        panel = win.marks_panel
        handle = panel.split.handle(1)
        was = panel.split.sizes()
        drag(handle, handle.rect().center(), 0, 45)
        self.assertNotEqual(panel.split.sizes(), was)
        header = panel.table.horizontalHeader()
        border = QPoint(header.sectionViewportPosition(0) + header.sectionSize(0) - 2, header.height() // 2)
        drag(header.viewport(), border, -40, 0)
        sizes, width = panel.split.sizes(), panel.table.columnWidth(0)
        self.assertLess(width, 100)
        self.close(win)
        again = self.make(ini)
        drain(6)
        self.assertEqual(again.marks_panel.table.columnWidth(0), width)
        self.assertEqual(again.marks_panel.split.sizes(), sizes)

    def test_the_labels_dialog_keeps_its_size(self):
        from PySide6.QtCore import QTimer
        ini = fresh("labels.ini")

        def open_dialog(win, act):
            seen = {}

            def with_it():
                dlg = win.marks_actions.labels_dialog
                if dlg is None or not dlg.isVisible():
                    QTimer.singleShot(10, with_it)
                    return

                def now():
                    act(dlg, seen)
                    dlg.reject()
                QTimer.singleShot(60, now)
            win.marks_actions.labels_dialog = None
            QTimer.singleShot(0, with_it)
            win.marks_actions.edit_labels.trigger()
            drain()
            return seen
        win = self.make(ini)
        open_dialog(win, lambda d, seen: d.resize(577, 488))
        self.close(win)
        again = self.make(ini)
        seen = open_dialog(again, lambda d, seen: seen.update(size=(d.width(), d.height())))
        self.assertEqual(seen["size"], (577, 488))

    def test_each_file_chooser_starts_where_it_was_used_last(self):
        from PySide6.QtWidgets import QFileDialog
        ini = fresh("choosers.ini")
        gpx_folder = fresh("gpx-folder")
        gpx_folder.mkdir()
        gpx = gpx_folder / "walk route.gpx"
        gpx.write_bytes(Path(STATE["gpx"]).read_bytes())
        csv_folder = fresh("csv-folder")
        csv_folder.mkdir()
        asked = {"gpx": [], "csv": []}
        with mock.patch("gazewake_qt.map_panel.ask_for_gpx", lambda parent=None, folder="": asked["gpx"].append(folder) or str(gpx)), \
                mock.patch.object(QFileDialog, "getSaveFileName", lambda parent, title, start, *a: (asked["csv"].append(start), (str(csv_folder / "m.csv"), ""))[1]):
            win = self.make(ini, rec=self.fresh_record())
            win.act_open_gpx.trigger()
            self.assertTrue(wait(lambda: not win.map_panel.busy))
            win.marks_actions.export_csv.trigger()
            self.close(win)
            again = self.make(ini, rec=self.fresh_record())
            again.act_open_gpx.trigger()
            self.assertTrue(wait(lambda: not again.map_panel.busy))
            again.marks_actions.export_csv.trigger()
        self.assertNotEqual(asked["gpx"][0], str(gpx_folder))
        self.assertEqual(asked["gpx"][1], str(gpx_folder))
        self.assertEqual(asked["csv"][1], f"{csv_folder}/gazewake_annotations.csv")
        self.assertTrue((csv_folder / "m.csv").is_file())

    def test_the_dialog_for_a_recording_starts_in_the_folder_of_the_last_one(self):
        from gazewake_qt import __main__ as cli
        ini = fresh("cli.ini")
        recordings = fresh("recordings")
        recordings.mkdir()
        chosen = recordings / "export.zip"
        chosen.write_bytes(Path(STATE["zip"]).read_bytes())
        marks = fresh("cli-marks")

        def hook(launcher):
            launcher.load_window.close()                                 # the person stops the loading: only the choice of the file matters here
            launcher.load_window.loader.wait(60.0)
            self.app.quit()
        self.addCleanup(self.app.setStyleSheet, self.tm.stylesheet)
        from gazewake_qt import data
        self.addCleanup(data.set_annotations_dir, None)
        argv = ["--settings", str(ini), "--theme", "light", "--annotations-dir", str(marks)]
        self.app.setQuitOnLastWindowClosed(True)
        self.addCleanup(self.app.setQuitOnLastWindowClosed, False)
        from PySide6.QtCore import QTimer
        with mock.patch.object(cli, "ask_for_zip", return_value=str(chosen)) as ask:
            self.assertEqual(cli.main(argv, on_started=lambda launcher: QTimer.singleShot(0, lambda: hook(launcher))), 0)
            ask.assert_called_once_with()
        with mock.patch.object(cli, "ask_for_zip", return_value="") as ask:
            self.assertEqual(cli.main(argv), 0)
            ask.assert_called_once_with(str(recordings))

    def test_the_theme_comes_back_as_before(self):
        from gazewake_qt.window import LayoutSettings, resolve_theme_choice
        ini = fresh("theme.ini")
        win = self.make(ini)
        win.theme_actions["dark"].trigger()
        self.addCleanup(self.tm.set_choice, "light")
        self.assertEqual(resolve_theme_choice(None, LayoutSettings(ini))[0], "dark")


# ---------------------------------------------------------------------------------------------------------------------------------- damage and no file
class DamagedAndNone(QtCase):
    NAMES = ("viewer/arrangement", "viewer/gaze", "viewer/trail", "viewer/speed", "viewer/signals", "viewer/map/mode", "viewer/map/follow", "viewer/map/circle",
             "viewer/map/grid", "viewer/marks_split", "viewer/marks_columns", "dialogs/labels", "folders/gpx", "folders/marks_csv")

    def assert_usable(self, win):
        self.assertTrue(screens_of(BIG_SPEC)[0].available.contains(self.outer(win)))
        self.assertTrue(all(win.docks[k].isVisible() for k in ("video", "timeline", "playback")))
        self.assertEqual((win.ctl.show_gaze, win.ctl.show_trail, win.ctl.speed), (True, True, 1.0))
        self.assertEqual((win.map_panel.view.mode, win.map_panel.view.show_circle, win.map_panel.view.show_grid), ("plain", False, True))
        self.assertTrue({"gaze_pupil_left_mm", "fixations", "blinks"} <= win.ctl.visible)

    def test_damaged_values_of_every_kind_are_ignored(self):
        from PySide6.QtCore import QByteArray, QPoint
        junk = ("banana", "", "99", ["a", "b"], 12345, QByteArray(b"\x00\x01"), QPoint(1, 2), "{", '{"v":1}', '{"v":9,"d":{"x":true}}', '{"v":1,"d":null}',
                '{"v":1,"d":"text"}', '{"v":1,"d":[1,"a",null]}', '{"v":1,"d":{"x":1,"gaze_pupil_left_mm":"no"}}', "@Variant(", "x" * 600_000)
        for i, value in enumerate(junk):
            with self.subTest(value=str(value)[:40], n=i):
                ini = fresh("junk.ini")
                write_ini(ini, {"ui/" + name: value for name in self.NAMES})
                win = self.make(ini)
                self.assert_usable(win)
                self.assertEqual(win.started, "")
                self.click_tab(win, "Marks")
                win.act_gaze.trigger()                                   # and the program goes on writing
                self.close(win)
                self.assertFalse(self.make(ini).ctl.show_gaze)
                self._close_all()

    def test_a_damaged_arrangement_gives_way_to_the_saved_layout_and_to_the_default(self):
        ini = fresh("record.ini")
        win = self.make(ini)
        win.act_save.trigger()
        win.docks["map"].toggleViewAction().trigger()
        drain()
        self.close(win)
        good = json.loads(stored_text(ini, "ui/viewer/arrangement"))
        cases = {"kind": "other", "mode": "tiny", "state": "!!!", "sum": "0", "state_version": "1", "place": {"rect": "x"}, "windows": 5}
        cases2 = {"state": "AAAA", "state_version": 0, "place": None, "kind": None}
        for key, value in list(cases.items()) + list(cases2.items()):
            with self.subTest(key=key, value=value):
                bad = {"v": 1, "d": dict(good["d"], **{key: value})}
                write_ini(ini, {"ui/viewer/arrangement": json.dumps(bad)})
                self.assertIsNone(last_of(ini))
                w = self.make(ini)
                self.assertEqual(w.started, "layout", "the saved layout")
                self.assert_usable(w)
                self._close_all()
                write_ini(ini, {"ui/viewer/arrangement": json.dumps(good)})
        from PySide6.QtCore import QSettings
        q = QSettings(str(ini), QSettings.Format.IniFormat)
        q.remove("layout")
        q.remove("window")
        q.setValue("ui/viewer/arrangement", json.dumps({"v": 1, "d": dict(good["d"], sum="0")}))
        q.sync()
        w = self.make(ini)
        self.assertEqual(w.started, "")
        self.assert_usable(w)

    def test_a_state_that_qt_refuses_gives_way_too(self):
        from gazewake_qt import screens as S
        from gazewake_qt.window import LayoutSettings
        ini = fresh("refused.ini")
        LayoutSettings(ini).save_last({"kind": "saved", "mode": "compact", "state": b"not a state of any window" * 4,
                                       "place": {"rect": S.Rect(50, 50, 1500, 1100), "screen": "virtual"}, "windows": []})
        win = self.make(ini)
        self.assertEqual(win.started, "")
        self.assert_usable(win)
        self.assertTrue(win.toolbar.isVisible())

    def test_a_file_that_is_no_settings_file_at_all(self):
        ini = fresh("bytes.ini")
        ini.write_bytes(bytes(range(256)) * 40)
        win = self.make(ini)
        self.assert_usable(win)
        win.docks["map"].toggleViewAction().trigger()
        drain()
        self.close(win)
        self.assert_usable(self.make(fresh("after.ini")))
        self.close(self.make(ini))

    def test_a_settings_file_that_cannot_be_written_costs_only_the_memory(self):
        ini = fresh("readonly.ini")
        ini.write_text("[appearance]\ntheme=dark\n[ui]\nviewer\\gaze=false\n", encoding="utf-8")
        os.chmod(ini, stat.S_IREAD)
        self.addCleanup(os.chmod, ini, stat.S_IWRITE | stat.S_IREAD)
        before = ini.read_bytes()
        win = self.make(ini)
        self.assertFalse(win.ctl.show_gaze, "what is in it is still read")
        win.act_trail.trigger()
        win.docks["map"].toggleViewAction().trigger()
        self.drag_border(win)
        win.act_save.trigger()
        win.act_reset.trigger()
        self.click_tab(win, "Marks")
        pause(150)
        self.close(win)
        self.assertEqual(ini.read_bytes(), before)
        folder = fresh("a folder.ini")
        folder.mkdir()
        win = self.make(folder)                                          # a settings "file" that is a folder
        win.act_gaze.trigger()
        win.docks["map"].toggleViewAction().trigger()
        drain()
        self.close(win)

    def test_without_a_settings_path_nothing_is_stored(self):
        from gazewake_qt import ui_memory, window
        refuse = mock.Mock(side_effect=AssertionError("no settings object may be made"))
        before = sorted(p for p in STATE["dir"].rglob("*.ini"))
        with mock.patch.object(window, "QSettings", refuse), mock.patch.object(ui_memory, "QSettings", refuse), \
                mock.patch("gazewake_qt.map_panel.ask_for_gpx", lambda parent=None, folder="": STATE["gpx"]):
            win = self.make(None, rec=self.fresh_record())
            self.assertIsNone(win.settings)
            self.assertFalse(win.keeping.memory.stores)
            win.act_open_gpx.trigger()
            self.assertTrue(wait(lambda: not win.map_panel.busy))
            win.act_gaze.trigger()
            win.speed_actions[2.0].trigger()
            win.map_panel.act_grid.trigger()
            win.map_panel.act_tiles.trigger()
            win.signals_panel.rows["blinks"]._flip()
            win.docks["signals"].toggleViewAction().trigger()
            win.act_save.trigger()
            win.act_reset.trigger()
            win.act_window.trigger()
            pause(150)
            self.assertFalse(win.keeping.is_open)
            self.close(win)
        self.assertEqual(sorted(p for p in STATE["dir"].rglob("*.ini")), before)
        self.assertEqual(self.make(None).ctl.show_gaze, True)


# ---------------------------------------------------------------------------------------------------------------------------------- today's settings files
class SettingsFilesOfToday(QtCase):
    """A settings file in the key layout of the program before it remembered anything by itself (commit 35165fc), written here key by key."""

    def todays_file(self, ini):
        from PySide6.QtCore import QByteArray
        maker = self.make(None, start=False)
        maker.tabifyDockWidget(maker.docks["signals"], maker.docks["map"])
        maker.docks["map"].raise_()
        maker.docks["video2"].setFloating(True)
        maker.docks["video2"].setGeometry(1700, 200, 500, 380)
        maker.docks["video2"].show()
        drain(6)
        state, geometry, snapshot = maker.saveState(1), maker.saveGeometry(), maker.layout_snapshot()
        study = fresh("made-up study")
        study.mkdir()
        values = {"layout/state": state, "layout/geometry": geometry, "layout/version": 1, "layout/mode": "standard", "layout/choice": "standard",
                  "layout/rect": "300 200 1500 1100", "layout/screen": "virtual", "layout/screen_geometry": "0 0 2560 1440", "layout/maximized": False,
                  "layout/dpr": 1.0, "map/street_map": True, "window/geometry": QByteArray(geometry), "window/rect": "100 80 1300 1000", "window/screen": "virtual",
                  "window/screen_geometry": "0 0 2560 1440", "window/maximized": False, "window/dpr": 1.0, "windows/size": 1, "windows/1/rect": "900 500 640 480",
                  "windows/1/screen": "virtual", "windows/1/screen_geometry": "0 0 2560 1440", "windows/1/maximized": False, "windows/1/dpr": 1.0,
                  "appearance/theme": "dark", "study/folder": str(study),
                  "marks/presets": json.dumps(["Car", "Tree", "", "Shade", "", "", "", "", "Bench"])}
        write_ini(ini, values)
        return values, snapshot, str(study)

    def assert_kept(self, ini, values, but=()):
        for key, value in values.items():
            if key in but:
                continue
            got = stored_text(ini, key)
            self.assertIsNotNone(got, key)
            if isinstance(value, bool):
                self.assertEqual(str(got).lower(), str(value).lower(), key)
            elif isinstance(value, (int, float)):
                self.assertEqual(float(got), float(value), key)
            else:
                self.assertEqual(got, value, key)

    def test_everything_stored_today_loads_as_before_and_is_still_there_afterwards(self):
        from gazewake_qt.window import LayoutSettings, resolve_theme_choice
        ini = fresh("today.ini")
        values, snapshot, study = self.todays_file(ini)
        self.assertEqual(resolve_theme_choice(None, LayoutSettings(ini)), ("dark", "saved settings"))
        win = self.make(ini)
        self.assertEqual(win.started, "layout", "no arrangement used last yet: the saved layout, as before")
        self.assertEqual(win.layout_snapshot(), snapshot)
        self.assertEqual(win.geometry().getRect(), (300, 200, 1500, 1100), "at the place saved with it")
        self.assertEqual([w.geometry().getRect() for w in win.extra_windows], [(900, 500, 640, 480)])
        self.assertEqual((win._layout_choice, win.map_panel.act_tiles.isChecked()), ("standard", True))
        self.assertEqual(win.marks.presets()[:4], ["Car", "Tree", "", "Shade"])
        pause(150)
        self.assert_kept(ini, values)                                    # a start writes none of them
        self.assertIsNone(last_of(ini))
        self.close(win)
        window_keys = tuple(k for k in values if k.startswith("window/"))
        self.assert_kept(ini, values, but=window_keys)
        place = LayoutSettings(ini).load_place("window")
        self.assertEqual((place["rect"].as_tuple(), place["screen"], place["maximized"]), ((300, 200, 1500, 1100), "virtual", False), "the place at close, as before")
        self.assertIsNotNone(LayoutSettings(ini).load_window())
        # ... the study window on the same file
        from gazewake_qt import study_window as sw
        from gazewake_qt.study_model import StudyInfo, StudySettings
        read = []

        def scan(folder, progress=None, cancelled=None):
            read.append(str(folder))
            return StudyInfo(str(folder), str(folder), StudySettings(), [], [], None)
        w = sw.StudyWindow(self.tm, settings_path=str(ini), scan=scan)
        self.keep.append(w)
        w.show()
        self.assertTrue(wait(lambda: w.scanner is None and w.info is not None), w.message.text())
        self.assertEqual(read, [study])
        w.close()
        drain()
        self.assert_kept(ini, values, but=window_keys)
        # ... and a second start, after the person changed something
        win = self.make(ini)
        self.assertEqual(win.layout_snapshot(), snapshot)
        win.docks["video2"].toggleViewAction().trigger()
        win.theme_actions["light"].trigger()
        self.addCleanup(self.tm.set_choice, "light")
        drain()
        self.close(win)
        self.assert_kept(ini, values, but=window_keys + ("appearance/theme",))
        win = self.make(ini)
        self.assertEqual(win.started, "last")
        self.assertTrue(win.docks["video2"].isHidden())
        win.act_restore.trigger()
        drain(6)
        self.assertEqual(win.layout_snapshot(), snapshot, "the saved layout is still the saved one")

    def test_a_file_with_only_a_window_place_starts_there(self):
        ini = fresh("today-window.ini")
        write_ini(ini, {"window/rect": "120 90 1400 1050", "window/screen": "virtual", "window/screen_geometry": "0 0 2560 1440", "window/maximized": False,
                        "window/dpr": 1.0})
        win = self.make(ini)
        self.assertEqual((win.started, win.geometry().getRect()), ("window", (120, 90, 1400, 1050)))


# ---------------------------------------------------------------------------------------------------------------------------------- through the study window
@unittest.skipUnless(HAVE_QT and HAVE_AV, "needs PySide6 and PyAV (the real viewer plays a small made-up video)")
class ThroughTheStudyWindow(QtCase):
    def test_the_next_participant_gets_the_viewer_as_the_one_before_was_left(self):
        import qt_long_helpers as helpers
        from gazewake_qt import data, study_window as sw
        from gazewake_qt.study_model import SOURCES, ParticipantInfo, SourceInfo, StudyInfo, StudySettings
        from gazewake_qt import window as viewer
        folder = fresh("participants")
        folder.mkdir()
        people = []
        for n in (1, 2):
            made = helpers.neon_like_export(folder / f"p{n}.zip", n_frames=45, seed=n)
            sources = {s: SourceInfo(s, "missing", [], [], "") for s in SOURCES}
            sources["eye"] = SourceInfo("eye", "ok", [], [], "")
            people.append(ParticipantInfo(f"P0{n}", "2031-06-03", str(folder / f"P0{n}"), sources, None, [], str(made["path"]), None))
        info = StudyInfo(str(folder), str(folder / "data"), StudySettings(local_tz="UTC"), people, [], None)
        ini = fresh("study.ini")
        self.addCleanup(data.set_annotations_dir, None)
        w = sw.StudyWindow(self.tm, settings_path=str(ini), player_kind="pyav", folder=info.root, scan=lambda f, progress=None, cancelled=None: info,
                           annotations_dir=str(fresh("study marks")), notice=lambda window, sentence: None)
        self.keep.append(w)
        w.show()
        self.assertTrue(wait(lambda: w.scanner is None and w.info is not None), w.message.text())

        def opened(row: int):
            w.list.setCurrentItem(w.list.topLevelItem(row))
            drain()
            self.assertTrue(w.open_participant(), w.message.text())
            self.assertTrue(wait(lambda: w.job is None and w.launcher is not None and w.launcher.window is not None, 90), w.message.text())
            shown = w.launcher.window
            self.assertIsInstance(w.launcher, viewer.Launcher)
            self.assertTrue(wait(lambda: shown.keeping.is_open))
            drain(4)
            return shown
        first = opened(0)
        first.setGeometry(260, 130, 1650, 1120)
        first.docks["map"].toggleViewAction().trigger()
        drain()
        self.drag_border(first)
        first.act_gaze.trigger()
        first.speed_actions[0.5].trigger()
        first.signals_panel.rows["saccades"]._flip()
        first.act_window.trigger()
        drain(6)
        seen = self.picture(first)
        second = opened(1)
        self.assertTrue(second.rec.label.startswith("P02"))
        self.assertEqual(self.picture(second), seen)
        self.assertEqual((second.ctl.show_gaze, second.ctl.speed, second.ctl.is_visible("saccades")), (False, 0.5, False))
        second.docks["map"].toggleViewAction().trigger()
        drain(4)
        self.assertTrue(w.close_viewer())
        drain(4)
        third = opened(0)
        self.assertFalse(third.docks["map"].isHidden())
        self.assertTrue(w.close_viewer())
        w.close()
        drain(4)


# ---------------------------------------------------------------------------------------------------------------------------------- the files
class SourceRules(unittest.TestCase):
    def test_the_new_files_are_ascii_with_lf_line_ends_and_small_and_the_helper_needs_no_viewer(self):
        import ast
        for rel in ("gazewake_qt/ui_memory.py", "gazewake_qt/viewer_memory.py", "tests/test_ui_memory.py"):
            raw = (ROOT / rel).read_bytes()
            self.assertNotIn(b"\r", raw, rel)
            raw.decode("ascii")
            self.assertLess(len(raw), 200_000, rel)
        tree = ast.parse((ROOT / "gazewake_qt" / "ui_memory.py").read_bytes())
        local = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level for a in n.names} | {
            n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level and n.module}
        self.assertEqual(local, {"screens"}, "the study windows use it: it must not load the viewer")


if __name__ == "__main__":
    unittest.main()
