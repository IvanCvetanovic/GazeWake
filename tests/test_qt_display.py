"""Tests of the Qt window on small screens, at high display scaling, with a second monitor and with a saved place (track W), and of the progress bar while the IMU table
is read. Everything is made up (tests/synthetic.py); no real recording is involved, and no window is ever shown on the desktop: the platform is `offscreen`.

What the tests prove, and what they cannot:
  * `ScreensPure` needs only the standard library (gazewake_qt/screens.py: rectangles and screen lists, no Qt): which screen a rectangle belongs to, where a saved
    rectangle goes when the screens changed, where a new video window goes. Many fake configurations (two screens side by side, one above the other, a screen to the left
    of the primary one with negative coordinates, an unplugged second screen, a saved rectangle bigger than the screen, an empty list, a screen of size 0, scales 1 to 2)
    and a seeded sweep of 2,000 random ones.
  * `WindowOnRealScaledScreens` starts the REAL MainWindow in a child process on an offscreen screen of a given size and scale (QT_SCALE_FACTOR; the screens come from the
    platform's own JSON configuration, so the screens are real QScreens) with the way the program starts it (fit_to_screen, restore_startup, show) and checks that the window,
    the video, the timeline and the playback bar lie inside the available area (the area of a Windows task bar, 48 logical pixels, is taken off; the frame of a window is
    taken as 16 x 40 pixels). THESE TESTS FAIL ON THE COMMITTED CODE (f481b62; see "Mutation proof" below).
  * `WindowOnFakeScreens` runs in this process with fake screen lists (`window.screens_provider`): saved layouts across a changed screen list, layouts of older
    versions, the precedence of a start, the screens that come and go, the "Move to screen" menu, full screen.
  * `TwoRealScreens` starts a child with TWO real offscreen screens (one at scale 1.5): the screen events, the menu and the placement of a new video window and of a floating
    panel. What no test here can prove: a real second monitor, a screen that really is unplugged while the program runs, a real change of the Windows scale, a 4K laptop at
    200 %, the real task bar and the real window frame. Those are UNPROVEN.
  * `ImuProgress` (needs PySide6): the loader's progress during the IMU table is monotone, moves while a piece is being parsed, reaches 100 %, and a cancel during the table is
    answered at once and ends the worker within one piece. Pieces are made small by patching data.IMU_CHUNK_BYTES, and a piece is held with an Event instead of a sleep.

Mutation proof: set GAZEWAKE_QT_PACKAGE_ROOT to a folder that holds a copy of the committed package (`git show HEAD:gazewake_qt/<file>` for every file; the committed code
has no screens.py, so the tests that import it error) and run this file; the probe children use that copy too. A timeout of a child is a failure, never a skip.
Run (the virtual environment of the spike):   <venv>/Scripts/python.exe -I -B -X utf8 tests/test_qt_display.py
Run (the default Python: only ScreensPure runs, the rest skips):   python -I -B -X utf8 tests/test_qt_display.py
"""
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = Path(os.environ.get("GAZEWAKE_QT_PACKAGE_ROOT") or ROOT)              # a folder with another copy of the gazewake_qt package (the mutation proof)
sys.path.insert(0, str(ROOT))                                                       # `gazewake` (the shipped program) always comes from the repository
sys.path.insert(0, str(PACKAGE_ROOT))                                               # `gazewake_qt` from the copy when there is one
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")                               # never the real platform: no window can appear on the desktop
PROBE = ROOT / "tests" / "qt_display_probe.py"
CHILD_TIMEOUT_S = 60

try:
    import PySide6.QtWidgets  # noqa: F401
    HAVE_QT = True
except ImportError:
    HAVE_QT = False
try:
    from gazewake_qt import screens as S
except ImportError as _e:                                                           # the committed code has no screens.py
    S = None
    SCREENS_ERROR = str(_e)

STATE: dict = {"children": []}

SMALL_SCREENS = [("1366x768", 1.25), ("1366x768", 1.5), ("1280x720", 1.5), ("1536x864", 1.25), ("1366x768", 1.0), ("1920x1080", 1.5)]      # compact layout (logical area under 1200 x 780)
BIG_SCREENS = [("1920x1080", 1.0), ("2560x1440", 1.0)]                                                                                        # the standard layout, unchanged


def setUpModule():
    STATE["tmp"] = tempfile.TemporaryDirectory(prefix="gw_qt_display_")
    STATE["old_home"] = os.environ.get("GAZEWAKE_HOME")
    os.environ["GAZEWAKE_HOME"] = str(Path(STATE["tmp"].name) / "home")             # nothing of the owner's folder is touched, whatever a window writes
    if not HAVE_QT:
        return
    import synthetic
    folder = Path(STATE["tmp"].name)
    STATE["zip"] = str(folder / "made-up.zip")
    synthetic.build_export_zip(STATE["zip"], seconds=8, deflate=False)
    STATE["zip60"] = str(folder / "made-up-60s.zip")
    STATE["info60"] = synthetic.build_export_zip(STATE["zip60"], seconds=60)
    STATE["zip_no_imu"] = str(folder / "made-up-no-imu.zip")
    synthetic.build_export_zip(STATE["zip_no_imu"], seconds=8, deflate=False, faults=("no:imu.csv",))
    from gazewake_qt import data
    STATE["loaded"] = data.load_all(STATE["zip"])


def tearDownModule():
    for child in STATE["children"]:
        kill_tree(child)
    if STATE.get("old_home") is None:
        os.environ.pop("GAZEWAKE_HOME", None)
    else:
        os.environ["GAZEWAKE_HOME"] = STATE["old_home"]
    STATE["tmp"].cleanup()


def kill_tree(child) -> None:
    if child.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True)       # this child and what it started, by process id (never by name)
    else:
        child.kill()


def qt_app():
    from gazewake_qt import appearance
    appearance.prepare_offscreen()
    return appearance.make_app()


def scr(name, x, y, w, h, taskbar=0, dpr=1.0, primary=False):
    return S.ScreenInfo(name, S.Rect(x, y, w, h), S.Rect(x, y, w, h - taskbar), dpr, primary)


def need_screens(test):
    if S is None:
        test.fail(f"gazewake_qt/screens.py does not exist in {PACKAGE_ROOT}: {SCREENS_ERROR}")


# ------------------------------------------------------------------------------------------------------------------------------ the pure functions: no extra packages
class ScreensPure(unittest.TestCase):
    def setUp(self):
        need_screens(self)
        R = S.Rect
        self.R = R
        self.one = [scr("A", 0, 0, 1920, 1080, taskbar=40, primary=True)]
        self.side = [scr("A", 0, 0, 1920, 1080, taskbar=40, primary=True), scr("B", 1920, 0, 2560, 1440, taskbar=0)]
        self.above = [scr("A", 0, 0, 1920, 1080, taskbar=40, primary=True), scr("B", 0, -1440, 2560, 1440)]
        self.left = [scr("A", 0, 0, 1920, 1080, taskbar=40, primary=True), scr("L", -1280, -100, 1280, 1024)]

    # ---- screen_for_rect
    def test_the_screen_with_the_biggest_overlap_holds_a_rectangle(self):
        R = self.R
        self.assertEqual(S.screen_for_rect(R(100, 100, 800, 600), self.side).name, "A")
        self.assertEqual(S.screen_for_rect(R(2100, 100, 800, 600), self.side).name, "B")
        self.assertEqual(S.screen_for_rect(R(1560, 100, 800, 600), self.side).name, "B", "360 of 800 pixels are on A, 440 on B: the biggest overlap wins")
        self.assertEqual(S.screen_for_rect(R(1500, 100, 800, 600), self.side).name, "A", "420 on A, 380 on B")
        self.assertEqual(S.screen_for_rect(R(100, -900, 800, 600), self.above).name, "B")
        self.assertEqual(S.screen_for_rect(R(-900, 10, 600, 400), self.left).name, "L", "negative coordinates")

    def test_a_tie_goes_to_the_primary_screen_and_a_rectangle_off_every_screen_to_the_primary_screen(self):
        R = self.R
        self.assertEqual(S.screen_for_rect(R(1520, 100, 800, 600), self.side).name, "A", "400 pixels on each: the primary screen")
        self.assertEqual(S.screen_for_rect(R(9000, 9000, 800, 600), self.side).name, "A")
        self.assertEqual(S.screen_for_rect(R(-5000, -5000, 100, 100), self.left).name, "A")

    def test_an_empty_list_a_screen_of_size_zero_and_an_empty_rectangle(self):
        R = self.R
        self.assertIsNone(S.screen_for_rect(R(0, 0, 100, 100), []))
        self.assertIsNone(S.screen_for_rect(R(0, 0, 100, 100), None))
        zero = [scr("Z", 0, 0, 0, 0, primary=True), scr("A", 0, 0, 1366, 768)]
        self.assertEqual([s.name for s in S.usable_screens(zero)], ["A"])
        self.assertEqual(S.screen_for_rect(R(10, 10, 100, 100), zero).name, "A")
        self.assertIsNone(S.primary_screen([scr("Z", 0, 0, 0, 0, primary=True)]))
        self.assertEqual(S.screen_for_rect(R(2100, 5, 0, 0), self.side).name, "B", "an empty rectangle belongs to the screen that holds its corner")
        self.assertEqual(S.screen_for_rect(R(99999, 5, 0, 0), self.side).name, "A")
        full = S.usable_screens([S.ScreenInfo("F", R(0, 0, 800, 600), R(0, 0, 0, 0), 1.0, True)])
        self.assertEqual(full[0].available, R(0, 0, 800, 600), "a report whose available area is empty falls back to the whole screen")

    # ---- restore_rect
    def test_a_rectangle_that_fits_stays_exactly_where_it_was(self):
        R = self.R
        for screens in (self.one, self.side, self.above, self.left):
            got, s = S.restore_rect(R(100, 80, 1000, 700), screens)
            self.assertEqual(got, R(100, 80, 1000, 700))
            self.assertEqual(s.name, "A")

    def test_a_window_on_the_second_monitor_stays_there_while_it_exists_and_comes_home_when_it_is_unplugged(self):
        R = self.R
        saved = R(2200, 200, 900, 700)
        got, s = S.restore_rect(saved, self.side)
        self.assertEqual((got, s.name), (saved, "B"))
        got, s = S.restore_rect(saved, self.one)                                     # the monitor was unplugged
        self.assertEqual(s.name, "A")
        self.assertTrue(self.one[0].available.contains(got))
        self.assertEqual((got.w, got.h), (900, 700), "its size is kept: it fits on the remaining screen")
        got, s = S.restore_rect(R(-900, 100, 600, 500), self.one)                    # a monitor at the left of the primary one was unplugged
        self.assertTrue(self.one[0].available.contains(got))

    def test_a_saved_rectangle_bigger_than_the_screen_is_cut_to_the_available_area_not_ignored(self):
        R = self.R
        got, s = S.restore_rect(R(50, 50, 3000, 2000), self.one)
        self.assertEqual(got, R(0, 0, 1920, 1040), "the whole available area (the 40 pixels of the task bar are taken off)")
        got, s = S.restore_rect(R(-300, -200, 2500, 700), self.one)
        self.assertEqual((got.w, got.h), (1920, 700))
        self.assertTrue(self.one[0].available.contains(got))

    def test_a_resolution_that_became_smaller(self):
        R = self.R
        small = [scr("A", 0, 0, 1280, 720, taskbar=48, primary=True)]
        got, s = S.restore_rect(R(212, 26, 1496, 980), small)                         # a window of 1480 x 940 on a screen of 1366 x 768 at 150 %
        self.assertEqual(got, R(0, 0, 1280, 672))

    def test_the_screen_keeps_its_name_and_the_window_keeps_its_place_on_it_after_the_screens_were_rearranged(self):
        R = self.R
        before = scr("B", 1920, 0, 2560, 1440)                                       # B was to the right of A ...
        after = [scr("A", 0, 0, 1920, 1080, primary=True), scr("B", -2560, 0, 2560, 1440)]    # ... and is now to its left
        got, s = S.restore_rect(R(1920 + 100, 50, 800, 600), after, saved_screen="B", saved_screen_geometry=before.geometry)
        self.assertEqual((s.name, got), ("B", R(-2560 + 100, 50, 800, 600)))
        got, s = S.restore_rect(R(1920 + 100, 50, 800, 600), self.one, saved_screen="B", saved_screen_geometry=before.geometry)
        self.assertEqual(s.name, "A", "B is gone: the window comes to the primary screen")
        self.assertTrue(self.one[0].available.contains(got))

    def test_an_empty_screen_list_changes_nothing_and_a_zero_size_saved_rectangle_gets_a_size_from_the_screen_it_is_on(self):
        R = self.R
        self.assertEqual(S.restore_rect(R(5, 6, 700, 500), []), (R(5, 6, 700, 500), None))
        got, s = S.restore_rect(R(10, 10, 0, 0), self.one, min_size=(300, 200))
        self.assertGreaterEqual((got.w, got.h), (300, 200))
        self.assertTrue(self.one[0].available.contains(got))

    def test_a_sweep_of_random_configurations_every_result_is_inside_a_screen_with_a_usable_title_bar(self):
        R = self.R
        rnd = random.Random(20261123)
        arrangements = [lambda a, b: [a, b], lambda a, b: [a, b.__class__(b.name, R(a.geometry.right, 0, b.geometry.w, b.geometry.h), R(a.geometry.right, 0, b.geometry.w, b.available.h), b.dpr, False)],
                        lambda a, b: [a, b.__class__(b.name, R(0, -b.geometry.h, b.geometry.w, b.geometry.h), R(0, -b.geometry.h, b.geometry.w, b.available.h), b.dpr, False)],
                        lambda a, b: [a, b.__class__(b.name, R(-b.geometry.w, -50, b.geometry.w, b.geometry.h), R(-b.geometry.w, -50, b.geometry.w, b.available.h), b.dpr, False)]]
        sizes = [(1366, 768), (1280, 720), (1920, 1080), (2560, 1440), (3840, 2160), (1024, 600), (911, 512), (853, 480)]
        checked = bad = 0
        for n in range(2000):
            w, h = rnd.choice(sizes)
            a = scr("A", 0, 0, w, h, taskbar=rnd.choice((0, 40, 48)), dpr=rnd.choice((1.0, 1.25, 1.5, 2.0)), primary=True)
            w2, h2 = rnd.choice(sizes)
            b = scr("B", 0, 0, w2, h2, taskbar=rnd.choice((0, 48)), dpr=rnd.choice((1.0, 1.5)))
            screens = rnd.choice(arrangements)(a, b)[:rnd.choice((1, 2, 2))]
            if rnd.random() < 0.1:
                screens = screens + [scr("Z", 5000, 5000, 0, 0)]                       # a screen of size 0 in the list
            saved = R(rnd.randint(-6000, 7000), rnd.randint(-4000, 5000), rnd.randint(40, 4200), rnd.randint(40, 2600))
            got, s = S.restore_rect(saved, screens)
            checked += 1
            self.assertIsNotNone(s, (screens, saved))
            self.assertTrue(s.available.contains(got), f"result {got} not inside {s.available}: saved {saved}, screens {screens}")
            self.assertTrue(S.title_bar_usable(got, screens), (got, screens))
            if saved.w <= s.available.w and saved.h <= s.available.h:
                self.assertEqual((got.w, got.h), (saved.w, saved.h), f"the size is kept when it fits: {saved} -> {got} on {s.name}")
            again, _ = S.restore_rect(got, screens)
            self.assertEqual(again, got, "restoring a restored rectangle changes nothing")
            if s.name != S.screen_for_rect(saved, screens).name:
                bad += 1
        self.assertEqual((checked, bad), (2000, 0), "the screen that holds most of the saved rectangle is the one that holds the result")

    def test_the_title_bar_must_be_visible_not_only_a_corner(self):
        R = self.R
        self.assertTrue(S.title_bar_usable(R(100, 100, 800, 600), self.one))
        self.assertFalse(S.title_bar_usable(R(100, -20, 800, 600), self.one), "the title bar is partly above the screen")
        self.assertFalse(S.title_bar_usable(R(1900, 100, 800, 600), self.one), "20 pixels of it are on the screen")
        self.assertFalse(S.title_bar_usable(R(1850, 100, 800, 600), self.one), "70 pixels of it are on the screen: too little to grab")
        self.assertTrue(S.title_bar_usable(R(1824, 100, 800, 600), self.one), "96 pixels")
        self.assertTrue(S.title_bar_usable(R(1900, 100, 20, 600), self.one), "a window narrower than the minimum counts with its whole width")
        self.assertFalse(S.title_bar_usable(R(0, 0, 0, 0), self.one))
        self.assertFalse(S.title_bar_usable(R(100, 100, 800, 600), []))

    # ---- fit_rect
    def test_fit_rect_keeps_the_size_when_it_fits_and_moves_the_least(self):
        R = self.R
        area = R(0, 0, 1000, 700)
        self.assertEqual(S.fit_rect(R(10, 10, 500, 400), area), R(10, 10, 500, 400))
        self.assertEqual(S.fit_rect(R(800, 600, 500, 400), area), R(500, 300, 500, 400))
        self.assertEqual(S.fit_rect(R(-50, -50, 500, 400), area), R(0, 0, 500, 400))
        self.assertEqual(S.fit_rect(R(0, 0, 5000, 400), area), R(0, 0, 1000, 400))
        self.assertEqual(S.fit_rect(R(0, 0, 100, 100), area, min_size=(300, 200)), R(0, 0, 300, 200))
        self.assertEqual(S.fit_rect(R(0, 0, 100, 100), R(0, 0, 200, 150), min_size=(300, 200)), R(0, 0, 200, 150), "a minimum bigger than the area cannot be given")
        self.assertEqual(S.fit_rect(R(1, 2, 3, 4), R(0, 0, 0, 0)), R(1, 2, 3, 4), "an empty area changes nothing")

    # ---- where new windows go
    def test_a_new_video_window_goes_to_the_screen_the_main_window_is_not_on(self):
        R = self.R
        main = R(100, 50, 1480, 940)
        rect, s = S.new_window_rect((760, 580), main, self.side)
        self.assertEqual(s.name, "B")
        self.assertTrue(self.side[1].available.contains(rect))
        self.assertEqual((rect.w, rect.h), (760, 580))
        rect, s = S.new_window_rect((760, 580), R(2100, 50, 1480, 940), self.side)
        self.assertEqual(s.name, "A", "the main window is on B: the new one goes to A")
        rect, s = S.new_window_rect((760, 580), main, self.above)
        self.assertEqual(s.name, "B")
        rect, s = S.new_window_rect((760, 580), main, self.left)
        self.assertEqual(s.name, "L")
        self.assertTrue(self.left[1].available.contains(rect))

    def test_with_three_screens_the_nearest_other_one_is_taken_and_with_one_screen_the_window_stays_near_the_main_one_inside_the_screen(self):
        R = self.R
        three = [scr("A", 0, 0, 1920, 1080, primary=True), scr("B", 1920, 0, 1920, 1080), scr("C", 3840, 0, 1920, 1080)]
        self.assertEqual(S.other_screen(R(2000, 100, 800, 600), three).name, "A", "the main window is on B: A and C are equally near, the earlier one wins")
        self.assertEqual(S.other_screen(R(100, 100, 800, 600), three).name, "B", "from A the nearest is B, not C")
        self.assertEqual(S.other_screen(R(3900, 100, 800, 600), three).name, "B")
        self.assertIsNone(S.other_screen(R(100, 100, 800, 600), self.one))
        self.assertIsNone(S.other_screen(R(100, 100, 800, 600), []))
        main = R(100, 50, 1480, 940)
        rect, s = S.new_window_rect((760, 580), main, self.one)
        self.assertEqual(s.name, "A")
        self.assertTrue(self.one[0].available.contains(rect))
        rect2, _ = S.new_window_rect((760, 580), main, self.one, index=1)
        self.assertNotEqual(rect, rect2, "the next window is cascaded")
        rect, s = S.new_window_rect((760, 580), R(0, 0, 1280, 700), [scr("A", 0, 0, 1280, 720, taskbar=48, primary=True)], index=5)
        self.assertEqual(rect.w, 760)
        self.assertTrue(S.Rect(0, 0, 1280, 672).contains(rect), rect)
        rect, s = S.new_window_rect((760, 580), main, [])
        self.assertIsNone(s)

    def test_a_floating_panel_goes_next_to_the_main_window_with_one_screen_and_to_the_other_screen_with_two(self):
        R = self.R
        main = R(100, 50, 1480, 940)
        rect, s = S.floating_dock_rect((520, 420), main, self.one)
        self.assertEqual(s.name, "A")
        self.assertTrue(self.one[0].available.contains(rect))
        rect, s = S.floating_dock_rect((520, 420), main, self.side)
        self.assertEqual(s.name, "B")
        self.assertTrue(self.side[1].available.contains(rect))
        rect, s = S.floating_dock_rect((3000, 2000), main, self.side)
        self.assertTrue(self.side[1].available.contains(rect), "a panel bigger than the screen is cut")

    # ---- the layout and the default size
    def test_the_layout_class_follows_the_available_logical_size_not_the_scale_factor(self):
        R = self.R
        for spec, want in (("1920x1080", "standard"), ("2560x1440", "standard"), ("1920x1080@1.25", "standard"), ("1366x768", "compact"), ("1366x768@1.25", "compact"),
                           ("1366x768@1.5", "compact"), ("1280x720@1.5", "compact"), ("1920x1080@1.5", "compact"), ("3840x2160@2", "standard"), ("3840x2160@1.5", "standard")):
            info = S.parse_screen_spec(spec)[0]
            self.assertEqual(S.layout_class(info.available), want, f"{spec}: available {info.available}")
        self.assertEqual(S.layout_class(R(0, 0, 0, 0)), "compact")
        self.assertEqual(S.layout_class(R(0, 0, S.STANDARD_MIN_W, S.STANDARD_MIN_H)), "standard")
        self.assertEqual(S.layout_class(R(0, 0, S.STANDARD_MIN_W - 1, S.STANDARD_MIN_H)), "compact")
        self.assertEqual(S.layout_class(R(0, 0, S.STANDARD_MIN_W, S.STANDARD_MIN_H - 1)), "compact")

    def test_a_virtual_screen_from_text_is_in_logical_pixels(self):
        info = S.parse_screen_spec("1366x768@1.5")[0]
        self.assertEqual((info.geometry.w, info.geometry.h, info.dpr), (911, 512, 1.5))
        self.assertEqual((info.available.w, info.available.h), (911, 472))
        self.assertEqual(S.parse_screen_spec("1920x1080@2")[0].geometry, S.Rect(0, 0, 960, 540))
        for bad in ("", "x", "1920", "1920x", "80x25", "1920x1080@0", "1920x1080@50", None, "abc"):
            self.assertIsNone(S.parse_screen_spec(bad), bad)

    def test_the_default_window_size_is_the_base_size_on_a_big_screen_and_the_whole_area_less_the_frame_on_a_small_one(self):
        R = self.R
        got = S.default_window_rect((1480, 940), R(0, 0, 1920, 1032))
        self.assertEqual((got.w, got.h), (1480, 940))
        self.assertTrue(R(0, 0, 1920, 1032).contains(S.inflate(got, S.FRAME_FALLBACK)))
        got = S.default_window_rect((1480, 940), R(0, 0, 911, 464))
        self.assertEqual((got.w, got.h), (911 - 16, 464 - 40))
        self.assertTrue(R(0, 0, 911, 464).contains(S.inflate(got, S.FRAME_FALLBACK)))

    # ---- precedence and small helpers
    def test_the_first_valid_candidate_wins_command_line_then_settings_then_default(self):
        valid = ("light", "dark", "system")
        self.assertEqual(S.pick_first_valid([("command line", "dark"), ("saved settings", "light")], valid, "system"), ("dark", "command line"))
        self.assertEqual(S.pick_first_valid([("command line", None), ("saved settings", "light")], valid, "system"), ("light", "saved settings"))
        self.assertEqual(S.pick_first_valid([("command line", ""), ("saved settings", "sepia")], valid, "system"), ("system", "default"), "a value that is not a choice is passed over")
        self.assertEqual(S.pick_first_valid([("command line", "sepia"), ("saved settings", "dark")], valid, "system"), ("dark", "saved settings"))
        self.assertEqual(S.pick_first_valid([], valid, "system"), ("system", "default"))

    def test_rectangles_survive_the_settings_file_and_garbage_is_refused(self):
        R = self.R
        for r in (R(0, 0, 10, 10), R(-1920, -50, 800, 600), R(5, 6, 7, 8)):
            self.assertEqual(S.rect_from_text(S.rect_to_text(r)), r)
        self.assertEqual(S.rect_from_text(["1", "2", "3", "4"]), R(1, 2, 3, 4), "an INI reader makes a list of a value with commas")
        for bad in (None, "", "a b c d", "1 2 3", "1 2 0 4", "1 2 3 -4", "1 2 3 4 5", float("nan"), "nan 1 2 3", "1 2 3 1e12", [1, 2], object()):
            self.assertIsNone(S.rect_from_text(bad), bad)

    def test_screens_are_described_for_the_menu(self):
        a, b = self.side
        self.assertEqual(S.describe_screen(a, 0, 2), "Screen 1 (main screen) - 1920 x 1080  [A]")
        self.assertEqual(S.describe_screen(b, 1, 2), "Screen 2 - 2560 x 1440  [B]")
        self.assertEqual(S.describe_screen(a, 0, 1), "Screen 1 - 1920 x 1080  [A]")


# ------------------------------------------------------------------------------------------------------------------------------ the real window in child processes
class ChildResult:
    def __init__(self, returncode, text, timed_out, seconds, data=None):
        self.returncode, self.text, self.timed_out, self.seconds, self.data = returncode, text, timed_out, seconds, data


def run_probe(spec: str, scale: float, what: str, config_json: str | None = None) -> ChildResult:
    """One child: the real window on an offscreen screen of `spec` (physical pixels, "1366x768") at `scale`, or on the screens of `config_json`. A hard limit; the child is
    killed by its process id when it overruns."""
    folder = Path(tempfile.mkdtemp(prefix="gw_probe_", dir=STATE["tmp"].name))
    if config_json is None:
        w, h = spec.split("x")
        config_json = json.dumps({"synchronousWindowSystemEvents": False, "windowFrameMargins": True,
                                  "screens": [{"name": "S", "x": 0, "y": 0, "width": int(w), "height": int(h), "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]})
    (folder / "screens.json").write_text(config_json, encoding="utf-8")
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen:configfile=screens.json"                  # relative: the platform string is split at every colon, so no drive letter can be in it
    env["QT_SCALE_FACTOR"] = str(scale)
    env.pop("GAZEWAKE_QT_SCREEN", None)
    out = folder / "out.json"
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(PROBE), STATE["zip"], str(out), what]
    t0 = time.perf_counter()
    child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=str(folder), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    STATE["children"].append(child)
    try:
        text, _ = child.communicate(timeout=CHILD_TIMEOUT_S)
        data = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else None
        return ChildResult(child.returncode, text.decode("utf-8", "replace"), False, time.perf_counter() - t0, data)
    except subprocess.TimeoutExpired:
        kill_tree(child)
        text, _ = child.communicate(timeout=20)
        return ChildResult(None, text.decode("utf-8", "replace"), True, time.perf_counter() - t0)


def inside(box, area) -> bool:
    x, y, w, h = box
    ax, ay, aw, ah = area
    return x >= ax and y >= ay and x + w <= ax + aw and y + h <= ay + ah


class WindowOnRealScaledScreens(unittest.TestCase):
    """The window as the program starts it, on screens of a given size and scale (child processes, real QScreens of the offscreen platform)."""

    def setUp(self):
        if not HAVE_QT:
            self.skipTest("needs PySide6")

    def probe(self, spec, scale, what="start"):
        child = run_probe(spec, scale, what)
        label = f"{spec} at {scale}"
        self.assertFalse(child.timed_out, f"{label}: the child did not finish within {CHILD_TIMEOUT_S} s and was killed:\n{child.text[-2000:]}")
        self.assertEqual(child.returncode, 0, f"{label}: exit code {child.returncode}:\n{child.text[-2500:]}")
        self.assertIsNotNone(child.data, f"{label}: no result:\n{child.text[-2000:]}")
        self.assertEqual(child.data["platform"], "offscreen")
        return child.data

    def assert_everything_is_inside_and_usable(self, res, tag, label, check_position=True):
        area = res["avail"]
        r = res[tag]
        screen = res["avail_screen"]
        self.assertTrue(r["outer"][2] <= screen[2] and r["outer"][3] <= screen[3],
                        f"{label}: the window with its frame is {r['outer'][2]} x {r['outer'][3]}, bigger than the screen {screen[2]} x {screen[3]} (the window's own minimum is {r['min_hint']})")
        self.assertGreaterEqual(r["video"][2], 240, f"{label}: the video is only {r['video'][2]} pixels wide")
        self.assertGreaterEqual(r["video"][3], 180, f"{label}: the video is only {r['video'][3]} pixels high (squeezed)")
        self.assertGreaterEqual(r["timeline"][2], 360, f"{label}: the timeline is only {r['timeline'][2]} pixels wide")
        self.assertGreaterEqual(r["timeline"][3], 120, f"{label}: the timeline is only {r['timeline'][3]} pixels high")
        self.assertLessEqual(r["timeline_rows_bottom"], r["timeline"][3], f"{label}: the timeline's rows end at {r['timeline_rows_bottom']} but the timeline is only {r['timeline'][3]} pixels high: "
                                                                          f"the lanes or the marks are cut off inside it ({len(r['timeline_rows'])} rows: {r['timeline_rows']})")
        self.assertGreaterEqual(r["playback"][3], r["playback_min_h"], f"{label}: the playback bar is cut ({r['playback'][3]} of {r['playback_min_h']} pixels high)")
        self.assertGreaterEqual(r["playback"][2], r["playback_min_w"], f"{label}: the playback bar is cut ({r['playback'][2]} of {r['playback_min_w']} pixels wide)")
        if not check_position:                                                        # (a regression guard for the big screens: the sizes only, the place of a window is the system's business there)
            return
        self.assertTrue(inside(r["outer"], area), f"{label}: the window with its frame {r['outer']} is not inside the available area {area} (the screen less a task bar of 48 pixels)")
        for name in ("video", "timeline", "playback"):
            self.assertTrue(inside(r[name], area), f"{label}: the {name} {r[name]} is not inside the available area {area}")

    def test_small_screens_and_high_scaling_open_inside_the_screen_with_a_usable_video_timeline_and_playback_bar(self):
        for spec, scale in SMALL_SCREENS:
            with self.subTest(screen=spec, scale=scale):
                res = self.probe(spec, scale)
                self.assert_everything_is_inside_and_usable(res, "start", f"{spec} at {scale}")
                self.assertEqual(res["start"]["mode"], "compact", f"{spec} at {scale}: logical area {res['avail']} gets the compact layout")
                self.assertFalse(res["start"]["toolbar_visible"], "the compact layout has no tool bar")
                self.assertTrue(res["start"]["visible"]["video"] and res["start"]["visible"]["timeline"] and res["start"]["visible"]["playback"])

    def test_reset_layout_on_a_small_screen_gives_the_compact_layout_again(self):
        for spec, scale in (("1366x768", 1.5), ("1280x720", 1.5)):
            with self.subTest(screen=spec, scale=scale):
                res = self.probe(spec, scale, "reset")
                self.assert_everything_is_inside_and_usable(res, "reset", f"{spec} at {scale} after Reset layout")
                self.assertEqual(res["reset"]["mode"], "compact")

    def test_the_normal_size_layouts_are_the_standard_layout_at_the_default_size(self):
        for spec, scale in BIG_SCREENS:
            with self.subTest(screen=spec, scale=scale):
                res = self.probe(spec, scale, "reset")
                for tag in ("start", "reset"):
                    r = res[tag]
                    self.assertIn(r["mode"], ("standard", ""), f"{spec}: standard layout ({tag}; the committed code has no notion of a mode)")
                    self.assertEqual(r["geometry"][2:], [1480, 940], "the default size is kept")
                    self.assertTrue(r["toolbar_visible"])
                    self.assertTrue(all(r["visible"][k] for k in ("video", "timeline", "signals", "map", "playback")), r["visible"])
                    self.assertFalse(r["visible"]["video2"])
                    self.assertGreaterEqual(r["video"][3], 300, "the video keeps its height")
                    self.assertEqual(r["video_view_min"], [240, 160])
                self.assert_everything_is_inside_and_usable(res, "start", f"{spec} at {scale}", check_position=False)

    def test_every_run_finished_well_inside_the_limit(self):
        child = run_probe("1366x768", 1.5, "start")
        self.assertFalse(child.timed_out)
        self.assertLess(child.seconds, CHILD_TIMEOUT_S * 0.75, "a child that needs most of its limit is a hang that happens to end")


class TwoRealScreens(unittest.TestCase):
    """A child with TWO real offscreen screens (A 1366 x 768 at scale 1, B 1920 x 1080 at scale 1.5, B to the right of A): the screen events and the menu."""

    CONFIG = json.dumps({"synchronousWindowSystemEvents": False, "windowFrameMargins": True, "screens": [
        {"name": "A", "x": 0, "y": 0, "width": 1366, "height": 768, "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1},
        {"name": "B", "x": 1366, "y": 0, "width": 1280, "height": 720, "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1.5}]})

    def setUp(self):
        if not HAVE_QT:
            self.skipTest("needs PySide6")

    def test_second_screen_events_menu_and_placement(self):
        child = run_probe("", 1.0, "two_screens", self.CONFIG)
        self.assertFalse(child.timed_out, f"the child did not finish within {CHILD_TIMEOUT_S} s:\n{child.text[-2000:]}")
        self.assertEqual(child.returncode, 0, child.text[-2500:])
        r = child.data
        self.assertEqual([s[0] for s in r["screens"]], ["A", "B"])
        self.assertEqual(r["screens"][1][3], 1.5, "the second screen has its own scale")
        self.assertTrue(r["menu_visible"], "with two screens the 'Move to screen' entry is listed")
        self.assertEqual(len(r["menu_entries"]), 2)
        self.assertIn("[A]", r["menu_entries"][0])
        self.assertIn("[B]", r["menu_entries"][1])
        b = r["screens"][1][2]
        self.assertTrue(inside(r["new_window"], b), f"a new video window goes to the other screen: {r['new_window']} not in {b}")
        self.assertTrue(inside(r["floating_dock"], b), f"a floating panel goes to the other screen: {r['floating_dock']} not in {b}")
        a = r["screens"][0][2]
        self.assertTrue(inside(r["main_after_remove"], a), f"the main window was on B: B is removed, the window is on A at once: {r['main_after_remove']}")
        self.assertTrue(inside(r["new_window_after_remove"], a), r["new_window_after_remove"])
        self.assertTrue(inside(r["floating_dock_after_remove"], a), r["floating_dock_after_remove"])
        if r["fullscreen"][0]:                                                      # (a platform that cannot make a window full screen is not tested for it)
            self.assertFalse(r["fullscreen"][1], "F11 makes the window fill its screen, and again brings it back")
        self.assertTrue(r["menu_entry_moved_window_to_b"], "the entry of screen 2 moves the video window there")


# ------------------------------------------------------------------------------------------------------------------------------ the window in this process, with fake screens
class WindowOnFakeScreens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not HAVE_QT:
            raise unittest.SkipTest("needs PySide6")
        from gazewake_qt import appearance
        cls.app = qt_app()
        assert cls.app.platformName() == "offscreen", cls.app.platformName()
        cls.tm = appearance.ThemeManager(cls.app, "light")
        cls.loaded = STATE["loaded"]

    def setUp(self):
        need_screens(self)
        self.windows = []
        self.counter = 0

    def tearDown(self):
        for w in self.windows:
            w.close()
        self.drain()

    def drain(self, rounds=3):
        from qt_long_helpers import drain
        drain(self.app, rounds)

    def make(self, provider, ini="layout.ini", show=True, tm=None):
        from qt_long_helpers import FakePlayer
        from gazewake_qt.controller import Controller
        from gazewake_qt.window import MainWindow
        ctl = Controller(self.loaded.rec, player=FakePlayer(self.loaded.rec.frame_ms, auto=True), tracks=self.loaded.tracks)
        win = MainWindow(self.loaded.rec, tm or self.tm, settings_path=Path(STATE["tmp"].name) / ini, controller=ctl)
        win.setAnimated(False)
        win.screens_provider = provider if callable(provider) else (lambda: list(provider))
        self.windows.append(win)
        if show:
            win.fit_to_screen()
            win.restore_startup()
            win.show()
            self.drain(6)
        return win

    def outer(self, widget):
        from gazewake_qt.window import margins_of
        g = widget.geometry()
        return S.inflate(S.Rect(g.x(), g.y(), g.width(), g.height()), margins_of(widget))

    def global_box(self, w):
        from PySide6.QtCore import QPoint
        p = w.mapToGlobal(QPoint(0, 0))
        return S.Rect(p.x(), p.y(), w.width(), w.height())

    # ---- the start on screens of every size (fake lists, the task bar of 48 pixels is taken off)
    def test_the_start_fits_every_screen_and_chooses_the_layout_by_the_logical_size(self):
        for spec in ("1920x1080", "2560x1440", "1920x1080@1.25", "1366x768", "1366x768@1.25", "1366x768@1.5", "1280x720@1.5", "1536x864@1.25", "1920x1080@1.5"):
            with self.subTest(screen=spec):
                infos = S.parse_screen_spec(spec, taskbar=48)
                area = infos[0].available
                win = self.make(infos, f"start-{spec}.ini")
                self.assertEqual(win._layout_mode, S.layout_class(area))
                self.assertTrue(area.contains(self.outer(win)), f"{spec}: window {self.outer(win)} not inside {area}")
                for name in ("video_view", "timeline", "playback"):
                    box = self.global_box(getattr(win, name))
                    self.assertTrue(area.contains(box), f"{spec}: {name} {box} not inside {area}")
                self.assertGreaterEqual(win.video_view.height(), 180, spec)
                self.assertGreaterEqual(win.playback.height(), win.playback.minimumSizeHint().height(), spec)
                self.assertTrue(win.layout_fits(area), f"{spec}: the minimum size of the layout {win._min_outer()} fits {area}")

    def test_the_standard_layouts_minimum_size_does_not_fit_a_small_screen_which_is_why_there_is_a_compact_one(self):
        infos = S.parse_screen_spec("1366x768@1.5", taskbar=48)
        win = self.make(infos, "min.ini", show=False)
        self.assertEqual(win._layout_mode, "standard", "a window that was just made has the standard layout")
        self.assertFalse(win.layout_fits(infos[0].available), f"the standard layout needs {win._min_outer()}, the area is {infos[0].available}")
        win.apply_default_layout(compact=True)
        self.assertTrue(win.layout_fits(infos[0].available), f"the compact layout needs {win._min_outer()}")

    def test_the_compact_layout_hides_what_does_not_fit_and_the_view_menu_shows_it_again(self):
        win = self.make(S.parse_screen_spec("1280x720@1.5", taskbar=48), "compact-menu.ini")
        self.assertEqual(win._layout_mode, "compact")
        for key, d in win.docks.items():
            if key not in ("video", "video2", "timeline", "playback"):
                self.assertFalse(d.isVisible(), f"{key} is hidden on a 853 pixel wide area")
                self.assertIn(d.toggleViewAction(), win.menu_view.actions(), f"{key} can be shown from the View menu")
        win.docks["signals"].toggleViewAction().trigger()
        self.drain()
        self.assertTrue(win.docks["signals"].isVisible())
        self.assertIn(win.toolbar.toggleViewAction(), win.menu_view.actions(), "the tool bar can be shown again")
        wide = self.make(S.parse_screen_spec("1366x768@1.25", taskbar=48), "compact-wide.ini")
        self.assertEqual(wide._layout_mode, "compact")
        others = [k for k in wide.docks if k not in ("video", "video2", "timeline", "playback")]
        self.assertTrue(all(wide.docks[k].isVisible() or wide.tabifiedDockWidgets(wide.docks[k]) for k in others), "on a 1093 pixel wide area they are tabs at the left")
        self.assertTrue(any(wide.docks[k].isVisible() for k in others))

    def test_reset_layout_follows_the_screen_the_window_is_on(self):
        provider = {"list": S.parse_screen_spec("1366x768@1.5", taskbar=48)}
        win = self.make(lambda: provider["list"], "reset.ini")
        self.assertEqual(win._layout_mode, "compact")
        provider["list"] = S.parse_screen_spec("2560x1440", taskbar=48)
        win.reset_layout()
        self.drain()
        self.assertEqual(win._layout_mode, "standard", "the window is now on a big screen")
        self.assertTrue(win.toolbar.isVisible())
        provider["list"] = S.parse_screen_spec("1366x768@1.5", taskbar=48)
        win.reset_layout()
        self.drain()
        self.assertEqual(win._layout_mode, "compact")
        self.assertFalse(win.toolbar.isVisible())
        self.assertEqual(win.video_view.minimumSize().width(), 180)

    # ---- saved layouts and places across a changed screen list
    def two_screens(self):
        return [scr("A", 0, 0, 1920, 1080, taskbar=40, primary=True), scr("B", 1920, 0, 2560, 1440)]

    def test_a_layout_saved_on_the_second_monitor_comes_back_on_the_first_one_when_the_monitor_is_gone(self):
        win = self.make(self.two_screens(), "swap.ini")
        win.setGeometry(2100, 120, 1480, 940)                                      # on B
        d2 = win.show_second_video_dock()
        d2.setGeometry(2300, 200, 520, 420)
        w2 = win.new_video_window()
        w2.setGeometry(3000, 300, 760, 580)
        self.drain()
        win.save_layout()
        saved_state = bytes(win.saveState(1))
        win.close()
        again = self.make([scr("A", 0, 0, 1920, 1080, taskbar=40, primary=True)], "swap.ini", show=False)
        again.show()
        self.assertTrue(again.restore_layout())
        self.drain(6)
        area = S.Rect(0, 0, 1920, 1040)
        self.assertTrue(area.contains(self.outer(again)), f"main window {self.outer(again)} is on the remaining screen")
        self.assertEqual((again.width(), again.height()), (1480, 940), "its size is kept: it fits")
        dock = again.docks["video2"]
        self.assertTrue(dock.isFloating() and dock.isVisible())
        self.assertTrue(area.contains(S.Rect(dock.x(), dock.y(), dock.width(), dock.height())), f"the floating panel {dock.geometry()} is moved onto the remaining screen")
        self.assertEqual(len(again.extra_windows), 1, "the extra video window is remembered")
        self.assertTrue(area.contains(self.outer(again.extra_windows[0])), self.outer(again.extra_windows[0]))
        self.assertEqual((again.extra_windows[0].width(), again.extra_windows[0].height()), (760, 580))
        self.assertTrue(saved_state)

    def test_a_layout_saved_on_a_big_screen_that_does_not_fit_a_small_one_becomes_the_compact_layout(self):
        win = self.make(S.parse_screen_spec("2560x1440", taskbar=48), "big-to-small.ini")
        self.assertEqual(win._layout_mode, "standard")
        win.save_layout()
        win.close()
        small = S.parse_screen_spec("1366x768@1.5", taskbar=48)
        again = self.make(small, "big-to-small.ini", show=False)
        again.show()
        self.assertTrue(again.restore_layout())
        self.drain(6)
        self.assertEqual(again._layout_mode, "compact", "a saved standard layout needs more room than this screen has")
        self.assertTrue(small[0].available.contains(self.outer(again)))
        self.assertTrue(again.layout_fits(small[0].available))

    def test_the_place_saved_when_the_window_closed_is_clamped_to_the_screens_not_ignored(self):
        win = self.make(self.two_screens(), "close-place.ini")
        win.setGeometry(2500, 300, 1480, 940)
        self.drain()
        win.close()
        again = self.make([scr("A", 0, 0, 1280, 720, taskbar=48, primary=True)], "close-place.ini", show=False)
        self.assertTrue(again.restore_window())
        again.show()
        self.drain(6)
        area = S.Rect(0, 0, 1280, 672)
        self.assertTrue(area.contains(self.outer(again)), f"{self.outer(again)} inside {area}")
        self.assertGreater(again.width(), 640, "cut to the screen, not reduced to a stub")
        self.assertTrue(again.layout_fits(area))

    def test_the_precedence_of_a_start_layout_then_window_place_then_defaults(self):
        provider = S.parse_screen_spec("2560x1440", taskbar=48)
        fresh = self.make(provider, "prec-none.ini", show=False)
        self.assertEqual(fresh.restore_startup(), "", "nothing saved: the defaults of this screen")
        self.assertTrue(fresh._restored is False)
        win = self.make(provider, "prec.ini")
        win.setGeometry(300, 200, 1000, 700)
        self.drain()
        win.close()                                                                    # the window place is saved when the window closes
        place_only = self.make(provider, "prec.ini", show=False)
        self.assertEqual(place_only.restore_startup(), "window")
        place_only.show()
        self.drain(4)
        self.assertEqual((place_only.width(), place_only.height()), (1000, 700))
        both = self.make(provider, "prec.ini")
        both.setGeometry(100, 100, 1200, 800)
        both.save_layout()                                                             # now a layout is saved as well, with a different place
        both.setGeometry(50, 60, 900, 650)
        self.drain()
        both.close()                                                                   # (the place saved at close is 900 x 650)
        starter = self.make(provider, "prec.ini", show=False)
        self.assertEqual(starter.restore_startup(), "layout", "a saved layout wins over the place saved at close")
        starter.show()
        self.drain(4)
        self.assertEqual((starter.width(), starter.height()), (1200, 800), "and its own place comes with it")

    def test_the_theme_precedence_command_line_over_saved_settings_over_the_default(self):
        from gazewake_qt.window import LayoutSettings, resolve_theme_choice
        path = Path(STATE["tmp"].name) / "theme.ini"
        s = LayoutSettings(path)
        self.assertEqual(resolve_theme_choice(None, s), ("system", "default"))
        self.assertEqual(resolve_theme_choice("dark", s), ("dark", "command line"))
        s.set_theme_choice("light")
        self.assertEqual(resolve_theme_choice(None, LayoutSettings(path)), ("light", "saved settings"))
        self.assertEqual(resolve_theme_choice("dark", LayoutSettings(path)), ("dark", "command line"), "the command line wins, and it does not overwrite the saved choice")
        self.assertEqual(LayoutSettings(path).theme_choice("system"), "light")
        self.assertEqual(resolve_theme_choice("sepia", LayoutSettings(path)), ("light", "saved settings"), "a command line value that is not a theme is passed over")
        self.assertEqual(resolve_theme_choice(None, None), ("system", "default"))

    # ---- layouts of older versions and damaged ones: never an exception
    def saved_layout_of_another_program(self, ini, dock_names, version=1, extra_settings=None):
        """A settings file as an older or newer program would have written it: a main window with other docks, saved with QMainWindow.saveState."""
        from PySide6.QtCore import QSettings, Qt
        from PySide6.QtWidgets import QDockWidget, QMainWindow, QWidget
        mw = QMainWindow()
        for name in dock_names:
            d = QDockWidget(name, mw)
            d.setObjectName(f"dock_{name}")
            d.setWidget(QWidget())
            mw.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d)
        state = mw.saveState(version)
        q = QSettings(str(Path(STATE["tmp"].name) / ini), QSettings.Format.IniFormat)
        q.setValue("layout/state", state)
        q.setValue("layout/geometry", mw.saveGeometry())
        q.setValue("layout/version", version)
        for k, v in (extra_settings or {}).items():
            q.setValue(k, v)
        q.sync()
        return state

    def test_a_layout_with_other_panels_than_this_version_has_restores_what_it_can_and_never_raises(self):
        provider = S.parse_screen_spec("2560x1440", taskbar=48)
        cases = {"missing docks": ["video", "timeline"], "extra docks": ["video", "timeline", "signals", "map", "playback", "old_panel", "another_old_panel"],
                 "none of ours": ["something", "else"], "no docks at all": []}
        for label, names in cases.items():
            with self.subTest(case=label):
                self.saved_layout_of_another_program(f"old-{label}.ini", names)
                win = self.make(provider, f"old-{label}.ini", show=False)
                win.show()
                result = win.restore_layout()                                     # must not raise
                self.drain(4)
                self.assertIsInstance(result, bool)
                area = provider[0].available
                self.assertTrue(area.contains(self.outer(win)), label)
                visible = [k for k, d in win.docks.items() if d.isVisible() or d.isFloating()]
                self.assertTrue({"video", "timeline", "playback"} <= set(visible) or not result, f"{label}: the panels that matter are still there, or the layout was refused ({visible})")
                for key, d in win.docks.items():
                    self.assertIn(d.toggleViewAction(), win.menu_view.actions(), f"{key} can always be shown from the menu")

    def test_an_unreadable_saved_layout_is_refused_without_an_exception_and_leaves_a_usable_default_layout(self):
        from PySide6.QtCore import QByteArray, QSettings
        provider = S.parse_screen_spec("2560x1440", taskbar=48)
        for label, blob in (("garbage", QByteArray(b"\x00\x01garbage" * 5)), ("one byte", QByteArray(b"x")), ("truncated", None)):
            with self.subTest(case=label):
                ini = f"bad-{label}.ini"
                win0 = self.make(provider, ini)
                good = bytes(win0.save_layout())
                win0.close()
                q = QSettings(str(Path(STATE["tmp"].name) / ini), QSettings.Format.IniFormat)
                q.setValue("layout/state", blob if blob is not None else QByteArray(good[: len(good) // 2]))
                q.setValue("layout/mode", "compact")
                q.setValue("layout/rect", "not a rectangle")
                q.sync()
                win = self.make(provider, ini, show=False)
                win.show()
                ok = win.restore_layout()
                self.drain(4)
                self.assertFalse(ok, label)
                self.assertTrue(win.docks["video"].isVisible() and win.docks["timeline"].isVisible() and win.docks["playback"].isVisible(), "a usable default layout is shown")
                self.assertTrue(provider[0].available.contains(self.outer(win)))

    def test_a_layout_of_an_older_version_is_restored_and_one_of_a_newer_version_or_without_a_version_is_not(self):
        import gazewake_qt.window as W
        provider = S.parse_screen_spec("2560x1440", taskbar=48)
        win0 = self.make(provider, "versions.ini")
        win0.tabifyDockWidget(win0.docks["signals"], win0.docks["map"])
        win0.save_layout()
        snap = win0.layout_snapshot()
        win0.close()
        from PySide6.QtCore import QSettings
        old = W.STATE_VERSION
        try:
            W.STATE_VERSION = 2                                                    # this program is "newer": the saved layout (version 1) is an OLDER one
            win = self.make(provider, "versions.ini", show=False)
            win.show()
            self.assertIsNotNone(win.settings.load_layout(), "an older layout is still offered")
            self.assertTrue(win.restore_layout())
            self.drain(4)
            self.assertEqual(win.layout_snapshot()["signals"]["tabbed_with"], snap["signals"]["tabbed_with"], "and it is restored")
            win.close()
            q = QSettings(str(Path(STATE["tmp"].name) / "versions.ini"), QSettings.Format.IniFormat)
            q.setValue("layout/version", 3)                                       # a layout of a program that is newer than this one
            q.sync()
            newer = self.make(provider, "versions.ini", show=False)
            self.assertIsNone(newer.settings.load_layout())
            self.assertFalse(newer.restore_layout())
            q.remove("layout/version")
            q.sync()
            nothing = self.make(provider, "versions.ini", show=False)
            self.assertIsNone(nothing.settings.load_layout(), "no version number: not trusted")
            self.assertEqual(nothing.restore_startup(), "window" if nothing.settings.load_place("window") else "")
        finally:
            W.STATE_VERSION = old

    def test_a_settings_file_with_damaged_place_values_is_ignored_value_by_value(self):
        from PySide6.QtCore import QSettings
        provider = S.parse_screen_spec("2560x1440", taskbar=48)
        path = Path(STATE["tmp"].name) / "damaged-place.ini"
        q = QSettings(str(path), QSettings.Format.IniFormat)
        for k, v in (("window/rect", "x y z w"), ("window/screen", "???"), ("window/screen_geometry", "1 2"), ("window/maximized", "maybe"), ("window/dpr", "fast"),
                     ("windows/size", "lots"), ("layout/mode", 5), ("layout/version", "two")):
            q.setValue(k, v)
        q.sync()
        win = self.make(provider, "damaged-place.ini", show=False)
        self.assertIsNone(win.settings.load_place("window"))
        self.assertEqual(win.settings.load_windows(), [])
        self.assertEqual(win.settings.layout_mode(), "standard")
        self.assertEqual(win.settings.layout_version(), 0)
        self.assertEqual(win.restore_startup(), "")
        win.show()
        self.drain(3)
        self.assertTrue(provider[0].available.contains(self.outer(win)))

    # ---- screens that come and go while the program runs
    def test_a_screen_that_is_removed_takes_its_windows_to_the_primary_screen_at_once(self):
        class Gone:
            def name(self):
                return "B"
        infos = self.two_screens()
        win = self.make(infos, "removed.ini")
        win.setGeometry(2100, 120, 1480, 940)
        d2 = win.show_second_video_dock()
        d2.setGeometry(2300, 200, 520, 420)
        w2 = win.new_video_window()
        w2.setGeometry(3000, 300, 760, 580)
        self.drain()
        self.assertTrue(infos[1].available.contains(self.outer(win)))
        win._screen_removed(Gone())                                               # Qt still lists screen B at this moment: the window ignores it by name
        a = infos[0].available
        self.assertTrue(a.contains(self.outer(win)), f"the main window moved at once: {self.outer(win)}")
        self.assertTrue(a.contains(S.Rect(d2.x(), d2.y(), d2.width(), d2.height())), f"the floating panel moved at once: {d2.geometry()}")
        self.assertTrue(a.contains(self.outer(w2)), f"the extra video window moved at once: {self.outer(w2)}")
        self.assertEqual(win._gone_screens, set(), "the removed screen is forgotten after the move (the list of Qt is right by then)")

    def test_the_signals_of_the_application_and_of_the_screens_run_the_same_check(self):
        from PySide6.QtGui import QGuiApplication
        infos = {"list": [scr("A", 0, 0, 1920, 1080, taskbar=40, primary=True)]}
        win = self.make(lambda: infos["list"], "wiring.ini")
        calls = []
        original = win.ensure_on_screens
        win.ensure_on_screens = lambda: calls.append(1) or original()           # (an instance attribute: _screen_check looks the method up when it runs)
        real = QGuiApplication.primaryScreen()
        for emit in (lambda: QGuiApplication.instance().screenAdded.emit(real), lambda: QGuiApplication.instance().primaryScreenChanged.emit(real),
                     lambda: real.geometryChanged.emit(real.geometry()), lambda: real.availableGeometryChanged.emit(real.availableGeometry()),
                     lambda: real.logicalDotsPerInchChanged.emit(real.logicalDotsPerInch())):
            calls.clear()
            emit()
            self.drain(2)
            self.assertEqual(len(calls), 1, "one check after the event")
        calls.clear()
        for _ in range(5):
            real.geometryChanged.emit(real.geometry())
        self.drain(2)
        self.assertEqual(len(calls), 1, "five events at once make one check")
        win.close()
        calls.clear()
        real.geometryChanged.emit(real.geometry())
        self.drain(2)
        self.assertEqual(calls, [], "a window that is closed does not react")

    def test_a_change_of_scale_keeps_the_logical_size_of_every_window_that_fits_and_cuts_the_one_that_does_not(self):
        infos = {"list": [scr("A", 0, 0, 1920, 1080, taskbar=40, dpr=1.0, primary=True)]}
        win = self.make(lambda: infos["list"], "scale.ini")
        win.setGeometry(300, 100, 1000, 650)
        w2 = win.new_video_window()
        w2.setGeometry(500, 300, 700, 500)
        self.drain()
        before = (win.width(), win.height(), w2.width(), w2.height())
        infos["list"] = [scr("A", 0, 0, 1707, 960, taskbar=40, dpr=1.5, primary=True)]        # the scale went from 100 % to 150 % on a 2560 x 1440 screen
        win._screen_check()
        self.assertEqual((win.width(), win.height(), w2.width(), w2.height()), before, "the logical sizes stay")
        self.assertTrue(infos["list"][0].available.contains(self.outer(win)))
        infos["list"] = [scr("A", 0, 0, 853, 480, taskbar=48, dpr=2.0, primary=True)]          # 150 % -> 200 % on a 1706 x 960 screen: the windows no longer fit
        win._screen_check()
        area = infos["list"][0].available
        self.assertTrue(area.contains(self.outer(win)), f"{self.outer(win)} in {area}")
        self.assertTrue(area.contains(self.outer(w2)))
        self.assertTrue(win.layout_fits(area), "and the layout was made compact")

    # ---- the second monitor menu, full screen, new windows
    def test_the_move_to_screen_menu_is_hidden_with_one_screen_and_lists_the_screens_with_two(self):
        infos = {"list": [scr("A", 0, 0, 1920, 1080, taskbar=40, primary=True)]}
        win = self.make(lambda: infos["list"], "menu.ini")
        self.assertFalse(win.menu_screens.menuAction().isVisible(), "one screen: nothing to choose")
        infos["list"] = self.two_screens()
        win._screen_check()
        self.assertTrue(win.menu_screens.menuAction().isVisible())
        self.assertEqual([a.text() for a in win.menu_screens.actions()], ["Screen 1 (main screen) - 1920 x 1080  [A]", "Screen 2 - 2560 x 1440  [B]"])
        self.assertIn(win.menu_screens.menuAction(), win.menu_view.actions())
        w = win.move_video_window_to_screen(1)                                     # no video window yet: one is opened on screen 2
        self.assertIs(w, win.extra_windows[0])
        self.drain()
        self.assertTrue(infos["list"][1].available.contains(self.outer(w)), self.outer(w))
        win.move_video_window_to_screen(0)
        self.drain()
        self.assertTrue(infos["list"][0].available.contains(self.outer(w)), "the same window moves to screen 1")
        self.assertEqual(len(win.extra_windows), 1)
        self.assertIsNone(win.move_video_window_to_screen(7))
        win.menu_screens.actions()[1].trigger()                                    # the entry itself
        self.drain()
        self.assertTrue(infos["list"][1].available.contains(self.outer(w)))
        infos["list"] = infos["list"][:1]
        win._screen_check()
        self.assertFalse(win.menu_screens.menuAction().isVisible(), "the second screen was unplugged: the entry goes")

    def test_a_floating_second_video_panel_is_the_one_that_moves_when_there_is_no_video_window(self):
        infos = self.two_screens()
        win = self.make(infos, "menu-dock.ini")
        win.setGeometry(100, 50, 1480, 940)
        d2 = win.show_second_video_dock()
        self.drain()
        self.assertTrue(infos[1].available.contains(S.Rect(d2.x(), d2.y(), d2.width(), d2.height())), "with two screens a floating panel opens on the other one")
        win.move_video_window_to_screen(0)
        self.drain()
        self.assertIs(win._video_window_to_move(), d2)
        self.assertTrue(infos[0].available.contains(S.Rect(d2.x(), d2.y(), d2.width(), d2.height())))
        self.assertEqual(win.extra_windows, [])

    def test_a_new_video_window_goes_to_the_other_screen_and_with_one_screen_next_to_the_main_window(self):
        two = self.two_screens()
        win = self.make(two, "newwin.ini")
        w = win.new_video_window()
        self.assertTrue(two[1].available.contains(self.outer(w)), self.outer(w))
        w.close()
        one = self.make([two[0]], "newwin1.ini")
        w = one.new_video_window()
        self.assertTrue(two[0].available.contains(self.outer(w)))
        w2 = one.new_video_window()
        self.assertNotEqual((w.x(), w.y()), (w2.x(), w2.y()), "cascaded")

    def test_full_screen_toggles_for_the_main_window_and_for_a_video_window_and_f11_is_bound_to_each(self):
        from PySide6.QtGui import QKeySequence
        win = self.make(self.two_screens(), "full.ini")
        self.assertEqual(win.act_fullscreen.shortcut(), QKeySequence("F11"))
        w = win.new_video_window()
        self.assertEqual(w.act_fullscreen.shortcut(), QKeySequence("F11"))
        from PySide6.QtCore import Qt
        self.assertEqual(win.act_fullscreen.shortcutContext(), Qt.ShortcutContext.WindowShortcut)
        self.assertEqual(w.act_fullscreen.shortcutContext(), Qt.ShortcutContext.WindowShortcut, "the two F11 keys are not ambiguous: each belongs to its own window")
        self.assertIn(win.act_fullscreen, win.menu_view.actions())
        win.act_fullscreen.trigger()
        self.drain()
        if not win.isFullScreen():
            self.skipTest("this platform does not make a window full screen (the real desktop is not tested here)")
        win.act_fullscreen.trigger()
        self.drain()
        self.assertFalse(win.isFullScreen())
        w.act_fullscreen.trigger()
        self.drain()
        self.assertTrue(w.isFullScreen())
        self.assertFalse(win.isFullScreen(), "only that window")
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtCore import QEvent
        w.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.drain()
        self.assertFalse(w.isFullScreen(), "Escape leaves full screen")

    def test_a_full_screen_window_is_left_alone_by_the_screen_check_and_a_maximised_place_is_remembered(self):
        win = self.make(self.two_screens(), "maxi.ini")
        win.showMaximized()
        self.drain()
        if not win.isMaximized():
            self.skipTest("this platform does not maximise a window")
        self.assertFalse(win.ensure_fits())
        place = win.capture_place()
        self.assertTrue(place["maximized"])
        self.assertGreaterEqual(place["rect"].w, 100, "the NORMAL rectangle is saved, not the maximised one")
        win.showNormal()


# ------------------------------------------------------------------------------------------------------------------------------ the IMU table: progress and cancel
class ImuProgress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not HAVE_QT:
            raise unittest.SkipTest("needs PySide6")
        cls.app = qt_app()

    def setUp(self):
        from gazewake_qt import data, loader
        self.data, self.loader_mod = data, loader
        self.old_chunk, self.old_tick, self.old_rate, self.old_slow = data.IMU_CHUNK_BYTES, loader.PACE_TICK_S, loader.DEFAULT_IMU_BYTES_PER_S, loader.IMU_SLOWDOWN
        self.real_parse = data.signal_files.parse_signals
        self.gate = threading.Event()

    def tearDown(self):
        self.gate.set()
        self.data.IMU_CHUNK_BYTES = self.old_chunk
        self.loader_mod.PACE_TICK_S = self.old_tick
        self.loader_mod.DEFAULT_IMU_BYTES_PER_S, self.loader_mod.IMU_SLOWDOWN = self.old_rate, self.old_slow
        self.data.signal_files.parse_signals = self.real_parse
        for t in threading.enumerate():
            if t.name.startswith("gazewake-load"):
                t.join(10)

    def small_pieces(self, n=6):
        """Make the IMU table of the 60 second export come in about `n` pieces."""
        size = {k.lower(): v for k, v in self.loader_mod._member_sizes(STATE["zip60"]).items()}["imu.csv"]
        self.data.IMU_CHUNK_BYTES = max(5_000, size // n)

    def hold_first_piece(self):
        """parse_signals that waits (on an Event, not by sleeping) at its first call from the IMU table; returns the list of calls and the Event that says it is waiting."""
        calls, entered = [], threading.Event()
        real = self.real_parse
        gate = self.gate

        def parse(*args, **kwargs):
            if kwargs.get("name") == "imu":
                calls.append(1)
                if len(calls) == 1:
                    entered.set()
                    if not gate.wait(60):
                        raise AssertionError("the test never released the first piece")
            return real(*args, **kwargs)
        self.data.signal_files.parse_signals = parse
        return calls, entered

    def start(self, zip_path, **options):
        from gazewake_qt.loader import Loader
        events = []
        loader = Loader(zip_path, **options)
        loader.progress.connect(lambda f, t, r, b: events.append((f, t, r, b)))
        return loader, events

    def pump(self, condition, timeout=30.0):
        from qt_long_helpers import wait_until
        return wait_until(self.app, condition, timeout)

    # ---- what the pacing relies on
    def test_data_load_reports_the_imu_stage_once_then_the_end_of_the_tables_at_the_tables_share_and_asks_cancelled_once_per_piece_plus_one(self):
        self.small_pieces(6)
        reports, asks, parses = [], [], []

        def parse(*args, **kwargs):
            if kwargs.get("name") == "imu":
                parses.append(len(asks))
            return self.real_parse(*args, **kwargs)
        self.data.signal_files.parse_signals = parse

        def cancelled():
            asks.append(1)
            return False
        self.data.load_all(STATE["zip60"], progress=lambda f, t, r, b: reports.append((f, t, len(asks))), cancelled=cancelled)
        imu = [i for i, (f, t, a) in enumerate(reports) if t.startswith(self.loader_mod.IMU_STAGE_PREFIX)]
        self.assertEqual(len(imu), 1, [t for f, t, a in reports])
        after = reports[imu[0] + 1]
        self.assertEqual(after[1], "Preparing the signals")
        self.assertAlmostEqual(after[0], self.loader_mod.TABLES_SHARE, places=6, msg="the report that ends the IMU table lands at the tables' share of the bar")
        self.assertLess(reports[imu[0]][0], self.loader_mod.TABLES_SHARE)
        self.assertGreaterEqual(len(parses), 4, "the table came in several pieces")
        self.assertEqual(after[2] - reports[imu[0]][2], len(parses) + 1, "cancelled() is asked once before each piece and once before the next step")
        est = self.loader_mod.estimate_imu(STATE["zip60"])
        self.assertLessEqual(abs(est[1] - len(parses)), 1, f"the estimate of the number of pieces ({est[1]}) is within one of the real one ({len(parses)})")
        self.assertEqual(est[0], {k.lower(): v for k, v in self.loader_mod._member_sizes(STATE["zip60"]).items()}["imu.csv"])

    def test_the_estimate_of_the_pieces_of_the_real_table_size(self):
        est = self.loader_mod.estimate_imu(STATE["zip60"])
        self.assertGreater(est[0], 100_000)
        self.assertEqual(est[1], 1, "a table of a minute is one piece at the real piece size")
        self.assertEqual(self.loader_mod.estimate_imu(STATE["zip_no_imu"]), (0, 0), "no IMU table: nothing to estimate")
        self.assertEqual(self.loader_mod.estimate_imu(str(Path(STATE["tmp"].name) / "does-not-exist.zip")), (0, 0))
        junk = Path(STATE["tmp"].name) / "junk.zip"
        junk.write_bytes(b"not a zip at all")
        self.assertEqual(self.loader_mod.estimate_imu(str(junk)), (0, 0))

    def test_the_paced_fraction_always_moves_never_reaches_the_cap_and_never_goes_back(self):
        pf, cap = self.loader_mod.paced_fraction, self.loader_mod.PACE_CAP
        last = -1.0
        for i in range(0, 4000):
            p = pf(i * 0.05, 4.0)
            self.assertGreaterEqual(p, last, "monotone in time")
            self.assertLess(p, cap + 1e-12)
            last = p
        self.assertEqual(pf(0.0, 4.0), 0.0)
        self.assertAlmostEqual(pf(4.0, 4.0), cap * 4.0 / 6.0, places=9, msg="about two thirds of the cap when the expected time has passed")
        self.assertGreater(pf(40.0, 4.0), pf(20.0, 4.0), "a table that takes ten times longer than expected still moves the bar")
        self.assertGreaterEqual(pf(0.1, 4.0, pieces_done=3, pieces_expected=4), cap * 0.75 - 1e-9, "three of four pieces done is a floor")
        self.assertLessEqual(pf(1e9, 1e-9, pieces_done=99, pieces_expected=1), cap)
        self.assertGreaterEqual(pf(-5.0, 0.0), 0.0)

    # ---- the bar while a piece is parsed
    def test_the_bar_moves_while_a_piece_of_the_imu_table_is_being_parsed_and_never_goes_back_and_reaches_the_end(self):
        self.loader_mod.PACE_TICK_S = 0.01
        self.loader_mod.DEFAULT_IMU_BYTES_PER_S = 1000.0                           # the phase is expected to take minutes (whether or not the gaze tables were read fast enough
        self.loader_mod.IMU_SLOWDOWN = 1e6                                         # to measure a speed): every step is tiny, whatever the scheduler does to the pacing thread
        calls, entered = self.hold_first_piece()
        loader, events = self.start(STATE["zip60"])
        loader.start()
        self.assertTrue(self.pump(entered.is_set), "the first piece of the IMU table is being parsed")
        paced = lambda: [e for e in list(events) if " - about " in e[1]]                 # noqa: E731
        self.assertTrue(self.pump(lambda: len(paced()) >= 8, 30), "while that piece is held the bar still gets reports")
        held = len(calls)
        self.assertEqual(held, 1, "and the worker is still inside the first piece")
        start = [e for e in list(events) if e[1].startswith(self.loader_mod.IMU_STAGE_PREFIX) and " - about " not in e[1]][0]
        fr = [e[0] for e in list(events) if e[1].startswith(self.loader_mod.IMU_STAGE_PREFIX)]
        span = self.loader_mod.TABLES_SHARE - start[0]
        self.assertTrue(all(b > a for a, b in zip(fr, fr[1:])), f"every report of the IMU phase is a step forward, none stands still: {fr}")
        self.assertTrue(all(b - a < 0.25 * span for a, b in zip(fr, fr[1:])), "no step is bigger than a quarter of the phase (by construction here: the expected time is long)")
        self.assertLess(fr[-1], self.loader_mod.TABLES_SHARE, "the estimate stays below the end of the phase")
        self.gate.set()
        self.assertTrue(loader.wait(60))
        self.pump(lambda: loader.result is not None, 5)
        self.app.processEvents()
        allf = [e[0] for e in events]
        self.assertTrue(all(b >= a for a, b in zip(allf, allf[1:])), "the bar never goes back, over the whole load")
        self.assertEqual(allf[-1], 1.0)
        self.assertEqual(events[-1][1], "Done")
        self.assertGreater(loader.paced_calls, 0)
        self.assertIsNone(loader.error)
        self.assertEqual([t.name for t in threading.enumerate() if t.name == "gazewake-load-pace"], [], "the pacing thread ended with the load")

    def test_no_pacing_without_an_imu_table_or_when_the_imu_table_is_not_wanted(self):
        self.loader_mod.PACE_TICK_S = 0.001
        for label, path, options in (("no table", STATE["zip_no_imu"], {}), ("imu=False", STATE["zip60"], {"imu": False})):
            with self.subTest(case=label):
                loader, events = self.start(path, **options)
                loader.start()
                self.assertTrue(self.pump(lambda: loader.wait(0.01), 60))
                self.pump(lambda: loader.result is not None and events and events[-1][0] == 1.0, 5)
                self.assertEqual(loader.paced_calls, 0, label)
                self.assertTrue(all(" - about " not in e[1] for e in events))
                allf = [e[0] for e in events]
                self.assertTrue(allf and all(b >= a for a, b in zip(allf, allf[1:])) and allf[-1] == 1.0, label)

    def test_the_text_of_the_stage_says_that_it_is_an_estimate(self):
        self.loader_mod.PACE_TICK_S = 0.01
        calls, entered = self.hold_first_piece()
        loader, events = self.start(STATE["zip60"])
        loader.start()
        self.assertTrue(self.pump(entered.is_set))
        self.assertTrue(self.pump(lambda: any(" - about " in e[1] for e in list(events)), 20))
        text = [e[1] for e in list(events) if " - about " in e[1]][0]
        self.assertTrue(text.startswith("Reading the movement (IMU) table - about "), text)
        self.assertTrue(text.endswith(" %"))
        self.gate.set()
        self.assertTrue(loader.wait(60))

    # ---- cancel
    def test_cancel_during_the_imu_table_returns_at_once_emits_nothing_more_and_the_worker_ends_within_one_piece(self):
        self.small_pieces(6)
        self.loader_mod.PACE_TICK_S = 0.01
        calls, entered = self.hold_first_piece()
        loader, events = self.start(STATE["zip60"])
        loader.start()
        self.assertTrue(self.pump(entered.is_set))
        self.assertTrue(self.pump(lambda: loader.paced_calls >= 3, 20), "the pacing is running")
        t0 = time.perf_counter()
        loader.cancel()
        took = time.perf_counter() - t0
        self.assertLess(took, 1.0, "cancel() answers at once, whatever the worker is doing")
        self.assertTrue(loader.is_cancelled)
        self.pump(None, 0.1)                                                      # what was queued before the cancel is delivered now; nothing new may come
        seen = len(events)
        paced = loader.paced_calls
        self.gate.set()                                                           # the held piece finishes ...
        self.assertTrue(loader.wait(60), "... and the worker ends: it asked cancelled() before the next piece")
        self.pump(None, 0.05)
        self.assertEqual(len(calls), 1, "no second piece was started after the cancel")
        self.assertEqual(len(events), seen, "nothing was emitted after cancel() returned")
        self.assertEqual(loader.paced_calls, paced, "the pacing stopped at the cancel")
        self.assertIsNone(loader.result)
        self.assertIsNone(loader.error)
        self.assertTrue(self.pump(lambda: not any(t.name == "gazewake-load-pace" for t in threading.enumerate()), 5), "the pacing thread ended")

    def test_a_cancel_before_the_imu_table_never_starts_the_pacing_and_a_cancel_at_the_end_is_harmless(self):
        loader, events = self.start(STATE["zip60"])
        loader.cancel()
        loader.start()
        self.assertTrue(loader.wait(60))
        self.assertEqual(loader.paced_calls, 0)
        self.assertEqual(events, [])
        done, events2 = self.start(STATE["zip"])
        done.start()
        self.assertTrue(done.wait(60))
        done.cancel()
        done.cancel()
        self.assertIsNotNone(done.result)

    def test_closing_the_loading_window_during_the_imu_table_ends_the_worker_and_the_pacing(self):
        from gazewake_qt.window import LoadWindow
        self.loader_mod.PACE_TICK_S = 0.01
        calls, entered = self.hold_first_piece()
        self.small_pieces(6)
        win = LoadWindow(STATE["zip60"], None)
        abandoned = []
        win.abandoned.connect(lambda: abandoned.append(1))
        win.start()
        self.assertTrue(self.pump(entered.is_set))
        self.assertTrue(self.pump(lambda: win.loader.paced_calls >= 2, 20))
        self.pump(None, 0.1)
        self.assertIn("about", win.stage.text(), "the window shows that the number is an estimate")
        win.close()
        self.assertEqual(abandoned, [1])
        self.gate.set()
        self.assertTrue(win.loader.wait(60))
        self.assertEqual(len(calls), 1)
        self.assertTrue(self.pump(lambda: not any(t.name == "gazewake-load-pace" for t in threading.enumerate()), 5))
        win.deleteLater()


if __name__ == "__main__":
    unittest.main()
