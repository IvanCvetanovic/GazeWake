"""Tests of the Qt window on small screens, at high display scaling, with a second monitor and with a saved place (track W), of the window's real need and the choice of
layout (track C), of the shrinking playback bar, and of the loading bar while the IMU table is read. Everything is made up (tests/synthetic.py); no real recording is involved, and no
window is ever shown on the desktop: the platform is `offscreen`.

What the tests prove, and what they cannot:
  * `ScreensPure` needs only the standard library (gazewake_qt/screens.py: rectangles and screen lists, no Qt): which screen a rectangle belongs to, where a saved
    rectangle goes when the screens changed, where a new video window goes. Many fake configurations (two screens side by side, one above the other, a screen to the left
    of the primary one with negative coordinates, an unplugged second screen, a saved rectangle bigger than the screen, an empty list, a screen of size 0, scales 1 to 2)
    and a seeded sweep of 2,000 random ones.
  * `WindowOnRealScaledScreens` starts the REAL MainWindow in a child process on an offscreen screen of a given size and scale (QT_SCALE_FACTOR; the screens come from the
    platform's own JSON configuration, so the screens are real QScreens) with the way the program starts it (fit_to_screen, restore_startup, show) and checks that the window,
    the video, the timeline and the playback bar lie inside the available area (the area of a Windows task bar, 48 logical pixels, is taken off; the frame of a window is
    taken as 16 x 40 pixels), and that every row of the timeline is in view. It names 1920 x 1080 at 125 % and 1600 x 900 at 100 %, which the first version of the window fitting
    got wrong (the timeline was cut by 55 and 24 pixels), and 1280 x 720 and 1366 x 768 at 200 %, whose width fits and whose height is the documented limit.
  * `WindowOnAGridOfScreens` does the same for EVERY width from 800 to 2560 in steps of 64 and every height from 480 to 1440 in steps of 40 (the available area in logical
    pixels; scale 1; the scales 1.25, 1.5 and 2 take every other step because an area in logical pixels does not depend on the scale) in one child per scale, with a new window per cell,
    plus the named laptop screens and the corner below the limit. A cell whose window cannot be as small as the area (its own minimum size is bigger) is listed, not passed: they must be
    exactly the areas below the documented limit of 570 x 420 (the compact layout needs about 568 x 415 outer logical pixels).
  * `LayoutNeedsFollowTheRows` (fake screens): the timeline's minimum height is the height of its rows (a track, a lane, a mark row that is added raises it, at most six tracks count),
    the standard layout is chosen exactly where its measured need fits, and the pure constants of screens.py are not below that need.
  * `LayoutChoiceOnFakeScreens`: the View menu's Automatic / Standard / Compact layout: exclusive, remembered in the settings file, honoured by the start path, Reset layout and the screen
    check.
  * `PlaybackBarShrinks`: the bar's minimum width is the narrow form (about 480), the chips and the frame number give way to one speed menu button, nothing overlaps, every control works.
  * `WindowOnFakeScreens` runs in this process with fake screen lists (`window.screens_provider`): saved layouts across a changed screen list, layouts of older
    versions, the precedence of a start, the screens that come and go, the "Move to screen" menu, full screen.
  * `TwoRealScreens` starts a child with TWO real offscreen screens (one at scale 1.5): the screen events, the menu and the placement of a new video window and of a floating
    panel. What no test here can prove: a real second monitor, a screen that really is unplugged while the program runs, a real change of the Windows scale, a 4K laptop at
    200 %, the real task bar and the real window frame. Those are UNPROVEN.
  * `LoadingProgress` (needs PySide6): the IMU table is parsed in small pieces and the bar moves after every piece by the REAL share of its bytes (not by the clock), it never goes back
    (also when reports arrive out of order), and a cancel during the table is answered within one piece. `ImuPiecesAreTheSameTable`: the tracks read in small pieces are the tracks
    of the big pieces (blank first stretch, text late, a gap at a boundary, jitter). Pieces are made small by patching data.IMU_CHUNK_BYTES, and a piece is held with an Event.
  * `ProbeLeavesNothingBehind`: a probe run removes the folder it made.

Mutation proof: set GAZEWAKE_QT_PACKAGE_ROOT to a folder that holds a copy of the committed package (`git archive HEAD gazewake_qt`; cc73f59 has the window fitting but not the real
need of the rows) and run `WindowOnRealScaledScreens WindowOnAGridOfScreens`: the probe children use that copy too (it uses only what the committed code has), and the cells of
1920 x 1080 at 125 % and 1600 x 900 at 100 % fail with "N pixels cut off". A timeout of a child is a failure, never a skip.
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

FRAME_W, FRAME_H = 16, 40                                                           # the frame of a window that the probe assumes (see tests/qt_display_probe.py)
SMALL_SCREENS = [("1366x768", 1.25), ("1366x768", 1.5), ("1280x720", 1.5), ("1536x864", 1.25), ("1366x768", 1.0), ("1920x1080", 1.5),
                 ("1920x1080", 1.25), ("1600x900", 1.0), ("1440x900", 1.0), ("1536x864", 1.0), ("2560x1440", 1.5), ("1280x720", 1.0)]      # compact layout (the area is lower than the standard layout's real need)
BIG_SCREENS = [("1920x1080", 1.0), ("2560x1440", 1.0), ("3840x2160", 2.0), ("2560x1440", 1.25)]                                               # the standard layout, unchanged
WIDTH_ONLY_SCREENS = [("1280x720", 2.0), ("1366x768", 2.0)]                                                                                    # 640 x 312 and 683 x 336: the width fits, the height cannot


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
        for spec, want in (("1920x1080", "standard"), ("2560x1440", "standard"), ("1920x1080@1.25", "compact"), ("1600x900", "compact"), ("1366x768", "compact"), ("1366x768@1.25", "compact"),
                           ("1366x768@1.5", "compact"), ("1280x720@1.5", "compact"), ("1920x1080@1.5", "compact"), ("3840x2160@2", "standard"), ("3840x2160@1.5", "standard")):
            info = S.parse_screen_spec(spec)[0]
            self.assertEqual(S.layout_class(info.available), want, f"{spec}: available {info.available} (the pure constants stand in for the window's own measured need)")
        self.assertEqual(S.layout_class(R(0, 0, 0, 0)), "compact")
        self.assertEqual(S.layout_class(R(0, 0, S.STANDARD_MIN_W, S.STANDARD_MIN_H)), "standard")
        self.assertEqual(S.layout_class(R(0, 0, S.STANDARD_MIN_W - 1, S.STANDARD_MIN_H)), "compact")
        self.assertEqual(S.layout_class(R(0, 0, S.STANDARD_MIN_W, S.STANDARD_MIN_H - 1)), "compact")

    def test_the_layout_class_takes_the_need_the_window_measured_when_it_is_given(self):
        R = self.R
        self.assertEqual(S.layout_class(R(0, 0, 1536, 816), need=(1200, 816)), "standard")
        self.assertEqual(S.layout_class(R(0, 0, 1536, 815), need=(1200, 816)), "compact")
        self.assertEqual(S.layout_class(R(0, 0, 1199, 2000), need=(1200, 816)), "compact")
        self.assertEqual(S.layout_class(R(0, 0, 3000, 2000), need=(1200, 5000)), "compact", "a need that is bigger than any screen: always compact")
        self.assertEqual(S.layout_class(R(0, 0, 0, 0), need=(1, 1)), "compact")
        for name in ("STANDARD_MIN_W", "STANDARD_MIN_H", "STANDARD_VIDEO_COMFORT_H", "COMPACT_SIDE_MIN_W", "COMPACT_SIDE_MIN_H"):
            self.assertIn(name, S.__all__)
            self.assertIsInstance(getattr(S, name), int)
        self.assertGreaterEqual(S.STANDARD_MIN_H, 880 + S.STANDARD_VIDEO_COMFORT_H - 160, "the standard layout's minimum of about 880 pixels plus the comfort of its video")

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

    def test_the_two_most_common_laptop_settings_that_were_cut_get_every_timeline_row_in_view(self):
        """1920 x 1080 at 125 % (a 1536 x 816 area) and 1600 x 900 at 100 % (1600 x 852) got the standard layout whose timeline was cut by 55 and 24 pixels."""
        for spec, scale in (("1920x1080", 1.25), ("1600x900", 1.0)):
            with self.subTest(screen=spec, scale=scale):
                res = self.probe(spec, scale, "reset")
                for tag in ("start", "reset"):
                    r = res[tag]
                    cut = r["timeline_rows_bottom"] - r["timeline"][3]
                    self.assertLessEqual(cut, 0, f"{spec} at {scale} ({tag}, {r['mode']}): the timeline's rows end {cut} pixels below the timeline (its minimum size hint says {r['min_hint']})")
                    self.assertTrue(inside(r["outer"], res["avail"]), f"{spec} at {scale} ({tag}): {r['outer']} in {res['avail']}")

    def test_the_screens_that_are_wide_enough_now_but_not_high_enough_open_as_high_as_the_layout_needs_and_say_so(self):
        """1280 x 720 and 1366 x 768 at 200 % (a 640 x 312 and a 683 x 336 area): the playback bar shrank to 480 pixels, so the WIDTH fits; the compact layout needs about 415
        logical pixels of height (menu, status bar, the timeline's rows and the playback bar), so the height does not: the window is as high as it needs and is the documented
        limit (README), not a cut one."""
        for spec, scale in WIDTH_ONLY_SCREENS:
            with self.subTest(screen=spec, scale=scale):
                res = self.probe(spec, scale)
                r = res["start"]
                area = res["avail"]
                self.assertEqual(r["mode"], "compact")
                self.assertLessEqual(r["outer"][2], area[2], f"{spec} at {scale}: the width fits ({r['outer'][2]} of {area[2]}; the window's minimum is {r['min_hint']})")
                self.assertGreater(r["outer"][3], area[3], f"{spec} at {scale}: the area is only {area[3]} high, the window needs {r['outer'][3]}")
                self.assertLessEqual(r["outer"][3], DOCUMENTED_LIMIT[1] + 5, f"{spec} at {scale}: the window is no higher than the documented {DOCUMENTED_LIMIT[1]}")
                self.assertLessEqual(r["timeline_rows_bottom"], r["timeline"][3], "the window is as high as its rows need: nothing is cut inside it")
                self.assertGreaterEqual(r["playback"][3], r["playback_min_h"])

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
class FakeScreensCase(unittest.TestCase):
    """What the tests with fake screen lists share: a window made on a list (or a function that gives one), with its own settings file, shown and settled."""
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


class WindowOnFakeScreens(FakeScreensCase):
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

    def forget_what_was_used_last(self, ini):
        """The settings file as the program left it before it remembered the arrangement used the last time by itself (which now comes before everything else)."""
        from PySide6.QtCore import QSettings
        q = QSettings(str(Path(STATE["tmp"].name) / ini), QSettings.Format.IniFormat)
        q.remove("ui")
        q.sync()

    def test_the_precedence_of_a_start_layout_then_window_place_then_defaults(self):
        provider = S.parse_screen_spec("2560x1440", taskbar=48)
        fresh = self.make(provider, "prec-none.ini", show=False)
        self.assertEqual(fresh.restore_startup(), "", "nothing saved: the defaults of this screen")
        self.assertTrue(fresh._restored is False)
        win = self.make(provider, "prec.ini")
        low = win.minimumSizeHint().height() + 40                                      # (a size just above the layout's own minimum: the window cannot be lower than its panels need)
        win.setGeometry(300, 200, 1000, low)
        self.drain()
        win.close()                                                                    # the window place is saved when the window closes
        used_last = self.make(provider, "prec.ini", show=False)
        self.assertEqual(used_last.restore_startup(), "last", "the arrangement used the last time comes first")
        self.forget_what_was_used_last("prec.ini")
        place_only = self.make(provider, "prec.ini", show=False)
        self.assertEqual(place_only.restore_startup(), "window")
        place_only.show()
        self.drain(4)
        self.assertEqual((place_only.width(), place_only.height()), (1000, low))
        both = self.make(provider, "prec.ini")
        both.setGeometry(100, 100, 1200, low + 60)
        both.save_layout()                                                             # now a layout is saved as well, with a different place
        both.setGeometry(50, 60, 900, low + 10)
        self.drain()
        both.close()                                                                   # (the place saved at close is the smaller one)
        again = self.make(provider, "prec.ini", show=False)
        self.assertEqual(again.restore_startup(), "last", "what was used last wins over the saved layout")
        self.assertEqual((again.width(), again.height()), (900, low + 10))
        self.forget_what_was_used_last("prec.ini")
        starter = self.make(provider, "prec.ini", show=False)
        self.assertEqual(starter.restore_startup(), "layout", "a saved layout wins over the place saved at close")
        starter.show()
        self.drain(4)
        self.assertEqual((starter.width(), starter.height()), (1200, low + 60), "and its own place comes with it")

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
            self.forget_what_was_used_last("versions.ini")                        # this is about the saved layout and the place saved at close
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


# ------------------------------------------------------------------------------------------------------------------------------ the layout that the screen gets: the real need of the rows
class LayoutNeedsFollowTheRows(FakeScreensCase):
    """The window's minimum size, and with it the choice between the standard and the compact layout, comes from what the panels really need: the timeline's from its rows."""

    def fresh_home(self):
        """A new annotations folder for this test (a mark that is added is kept in a file of that folder, and every later window of the same recording would show its row)."""
        old = os.environ.get("GAZEWAKE_HOME")
        os.environ["GAZEWAKE_HOME"] = str(Path(STATE["tmp"].name) / ("home-" + self.id().rsplit(".", 1)[-1][:40]))
        self.addCleanup(lambda: os.environ.pop("GAZEWAKE_HOME", None) if old is None else os.environ.__setitem__("GAZEWAKE_HOME", old))

    def timeline_need(self, tl):
        from gazewake_qt import timeline as T
        tracks = min(len(tl.shown_tracks()), T.MIN_HINT_TRACKS)
        marks = len(tl.mark_lanes())
        lanes = len(tl.shown_lanes())
        rows = tracks * (tl.min_track_h + T.ROW_GAP) + lanes * (T.LANE_H + T.ROW_GAP) + marks * (T.MARK_ROW_H + T.ROW_GAP)
        return T.RULER_H + rows - (T.ROW_GAP if tracks + lanes + marks else 0) + T.BOTTOM_PAD

    def test_the_timelines_minimum_height_is_the_height_of_its_rows_and_follows_every_row_that_is_shown(self):
        from gazewake_qt import timeline as T
        self.fresh_home()
        win = self.make(S.parse_screen_spec("2560x1440", taskbar=48), "need-rows.ini")
        tl = win.timeline
        self.assertEqual(tl.minimumSizeHint().height(), self.timeline_need(tl), "three tracks, three lanes and the marks row of a made-up recording")
        self.assertEqual(tl.minimumSizeHint().height(), tl.need_height())
        self.assertGreater(tl.minimumSizeHint().height(), T.MIN_VIEW_H, "more than the old constant of 150, which cut every row below it")
        self.assertEqual(tl.minimumSize().height(), 0, "no fixed minimum: the hint is the minimum")
        base = win.minimumSizeHint().height()
        self.timeline_need_default = tl.minimumSizeHint().height()
        ids = [td.id for td in win.ctl.tracks if td.id not in win.ctl.visible]
        win.ctl.set_visible(ids[0], True)                                          # a fourth track
        self.drain(3)                                                              # (Qt tells the window about a changed hint on its next trip through the event loop)
        self.assertEqual(tl.minimumSizeHint().height(), self.timeline_need(tl))
        self.assertEqual(win.minimumSizeHint().height() - base, tl.min_track_h + T.ROW_GAP, "the whole window's minimum follows (updateGeometry)")
        for tid in ids[1:]:
            win.ctl.set_visible(tid, True)                                         # all of them: 13 more
        self.drain(3)
        self.assertGreater(len([1 for td in win.ctl.tracks if win.ctl.is_visible(td.id)]), T.MIN_HINT_TRACKS)
        capped = tl.minimumSizeHint().height()
        self.assertEqual(capped, self.timeline_need(tl))
        self.assertEqual(capped, T.RULER_H + T.MIN_HINT_TRACKS * (tl.min_track_h + T.ROW_GAP) + 3 * (T.LANE_H + T.ROW_GAP) + (T.MARK_ROW_H + T.ROW_GAP) - T.ROW_GAP + T.BOTTOM_PAD,
                         "no more than MIN_HINT_TRACKS tracks count: ticking every IMU column must not make the window taller than a screen")
        for tid in ids:
            win.ctl.set_visible(tid, False)
        self.drain(3)
        full = tl.minimumSizeHint().height()
        win.ctl.set_visible("fixations", False)                                    # a lane goes
        self.drain(3)
        self.assertEqual(tl.minimumSizeHint().height(), self.timeline_need(tl))
        self.assertEqual(full - tl.minimumSizeHint().height(), T.LANE_H + T.ROW_GAP)
        win.ctl.set_visible("fixations", True)
        self.drain(3)
        before = tl.minimumSizeHint().height()
        win.marks.add_point(1000.0, "a", lane="Second lane")                       # a second row of marks
        self.drain(2)
        self.assertEqual(tl.minimumSizeHint().height() - before, T.MARK_ROW_H + T.ROW_GAP, "a mark lane that comes is one more row")
        self.assertEqual(win.minimumSizeHint().height() - base, tl.minimumSizeHint().height() - self.timeline_need_default, "and the whole window's minimum follows it")
        self.assertEqual(tl.minimumSizeHint().height(), self.timeline_need(tl))

    def test_the_compact_layouts_thinner_tracks_make_the_hint_smaller_and_it_is_the_same_definition(self):
        win = self.make(S.parse_screen_spec("2560x1440", taskbar=48), "need-compact.ini", show=False)
        standard = win.timeline.minimumSizeHint().height()
        win.apply_default_layout(compact=True)
        compact = win.timeline.minimumSizeHint().height()
        self.assertEqual(compact, self.timeline_need(win.timeline))
        self.assertEqual(standard - compact, 3 * (50 - 16), "three tracks, each 34 pixels thinner")

    def test_a_window_as_high_as_its_minimum_shows_every_row_whatever_row_is_added(self):
        self.fresh_home()
        win = self.make(S.parse_screen_spec("1920x1080", taskbar=48), "need-fit.ini")
        tl = win.timeline
        for extra in (0, 1, 2):
            if extra == 1:
                win.ctl.set_visible([td.id for td in win.ctl.tracks if td.id not in win.ctl.visible][0], True)
            if extra == 2:
                win.marks.add_point(2000.0, "b", lane="Another lane")
            self.drain(3)
            win.resize(win.width(), win.minimumSizeHint().height())              # as small as the window can be
            self.drain(4)
            rows = tl.rows()
            self.assertLessEqual(max(r[2] + r[3] for r in rows), tl.height(), f"extra={extra}: the rows end at {max(r[2] + r[3] for r in rows)}, the timeline is {tl.height()} high")
            self.assertLessEqual(tl.need_height(), tl.height() + 0.5)

    def test_the_standard_layout_is_chosen_exactly_where_its_real_need_fits_and_the_constants_are_not_below_it(self):
        provider = {"list": S.parse_screen_spec("2560x1440", taskbar=48)}
        win = self.make(lambda: provider["list"], "need-choice.ini", show=False)
        win.apply_default_layout(compact=False)
        need_w, need_h = win.standard_need()
        min_w, min_h = win._min_outer()
        self.assertEqual(need_h, min_h + max(0, S.STANDARD_VIDEO_COMFORT_H - win.video_view.minimumSize().height()), "the real minimum plus what the video lacks of its comfort height")
        self.assertGreater(need_h, 880, "the timeline's rows are in it (the old constant of 780 left them cut)")
        self.assertGreaterEqual(S.STANDARD_MIN_H, need_h, "the pure constant is not below the real need: a row that is added there makes this fail until the constant follows")
        self.assertGreaterEqual(S.STANDARD_MIN_W, min_w)
        for dw, dh, want in ((0, 0, "standard"), (0, -1, "compact"), (-1, 0, "compact"), (300, 200, "standard")):
            provider["list"] = [scr("A", 0, 0, need_w + dw, need_h + dh + 48, taskbar=48, primary=True)]
            w2 = self.make(lambda: provider["list"], f"need-choice-{dw}-{dh}.ini", show=False)
            w2.fit_to_screen()
            self.assertEqual(w2._layout_mode, want, f"area {need_w + dw} x {need_h + dh}")
            self.assertEqual(w2._layout_mode, S.layout_class(provider["list"][0].available, need=(need_w, need_h)))

    def test_the_compact_layouts_side_tabs_need_width_and_height(self):
        for spec, want_side in (("1920x1080", True), ("1366x768", True), ("1366x768@1.5", False), ("1920x1080@2.5", False)):
            win = self.make(S.parse_screen_spec(spec, taskbar=48), f"side-{spec}.ini", show=False)
            win.apply_default_layout(compact=True)
            self.assertEqual(win._compact_side, want_side, spec)
        wide_short = self.make([scr("A", 0, 0, 1300, 480 + 48, taskbar=48, primary=True)], "side-short.ini", show=False)
        wide_short.apply_default_layout(compact=True)
        self.assertFalse(wide_short._compact_side, f"1300 pixels wide but only 480 high: the tabs would make the window {wide_short._min_outer()[1]} high")
        tall = self.make([scr("A", 0, 0, 1300, S.COMPACT_SIDE_MIN_H + 48, taskbar=48, primary=True)], "side-tall.ini", show=False)
        tall.apply_default_layout(compact=True)
        self.assertTrue(tall._compact_side)
        self.assertGreaterEqual(S.COMPACT_SIDE_MIN_H, tall._min_outer()[1], "the constant is not below the height that the side tabs need")


# ------------------------------------------------------------------------------------------------------------------------------ the View menu's choice of layout
class LayoutChoiceOnFakeScreens(FakeScreensCase):
    def test_the_view_menu_lists_three_exclusive_checkable_choices_and_automatic_is_the_default(self):
        win = self.make(S.parse_screen_spec("2560x1440", taskbar=48), "choice-menu.ini", show=False)
        acts = win.layout_choice_actions
        self.assertEqual([a.text() for a in acts.values()], ["Automatic layout", "Standard layout", "Compact layout"])
        self.assertTrue(all(a.isCheckable() for a in acts.values()))
        self.assertTrue(all(a in win.menu_view.actions() for a in acts.values()))
        self.assertEqual([k for k, a in acts.items() if a.isChecked()], ["auto"])
        self.assertTrue(win.layout_choice_group.isExclusive())
        acts["compact"].trigger()
        self.assertEqual([k for k, a in acts.items() if a.isChecked()], ["compact"])
        acts["compact"].trigger()
        self.assertEqual([k for k, a in acts.items() if a.isChecked()], ["compact"], "choosing the same again changes nothing")

    def test_compact_on_a_big_screen_and_standard_on_a_small_one_override_the_screen_and_are_remembered(self):
        big = {"list": S.parse_screen_spec("2560x1440", taskbar=48)}
        win = self.make(lambda: big["list"], "choice-a.ini")
        self.assertEqual(win._layout_mode, "standard", "the screen is big: automatic gives the standard layout")
        win.layout_choice_actions["compact"].trigger()
        self.drain(3)
        self.assertEqual(win._layout_mode, "compact", "the person asked for it: on any screen")
        self.assertFalse(win.toolbar.isVisible())
        self.assertEqual(win.settings.layout_choice(), "compact", "remembered in the settings file")
        self.assertEqual(win.docks["video"].titleBarWidget().height(), 24)
        win.close()
        again = self.make(lambda: big["list"], "choice-a.ini", show=False)         # a new window of the same settings file starts as the start path does
        self.assertEqual(again._layout_choice, "compact")
        self.assertTrue(again.layout_choice_actions["compact"].isChecked())
        again.fit_to_screen()
        again.restore_startup()
        self.assertEqual(again._layout_mode, "compact", "remembered for the next start, on the same big screen")
        small = {"list": S.parse_screen_spec("1366x768@1.5", taskbar=48)}
        win2 = self.make(lambda: small["list"], "choice-b.ini")
        self.assertEqual(win2._layout_mode, "compact")
        win2.layout_choice_actions["standard"].trigger()
        self.drain(3)
        self.assertEqual(win2._layout_mode, "standard", "the standard layout on a screen that is too small for it, because it was asked for")
        self.assertFalse(win2.layout_fits(small["list"][0].available), "(it does not fit: the person's choice)")
        self.assertTrue(win2.toolbar.isVisible())
        win2.ensure_fits()
        self.assertEqual(win2._layout_mode, "standard", "the screen check does not undo the choice")
        win2._screen_check()
        self.assertEqual(win2._layout_mode, "standard")
        win2.layout_choice_actions["auto"].trigger()
        self.drain(3)
        self.assertEqual(win2._layout_mode, "compact", "automatic again: the screen decides")
        self.assertTrue(win2.layout_fits(small["list"][0].available))
        self.assertEqual(win2.settings.layout_choice(), "auto")

    def test_reset_layout_and_set_layout_choice_follow_the_choice_and_a_wrong_choice_is_refused(self):
        provider = {"list": S.parse_screen_spec("2560x1440", taskbar=48)}
        win = self.make(lambda: provider["list"], "choice-c.ini")
        win.set_layout_choice("compact")
        provider["list"] = S.parse_screen_spec("2560x1440", taskbar=48)
        win.reset_layout()
        self.assertEqual(win._layout_mode, "compact", "Reset layout re-arranges as the choice says")
        win.set_layout_choice("auto")
        win.reset_layout()
        self.assertEqual(win._layout_mode, "standard")
        with self.assertRaises(ValueError):
            win.set_layout_choice("tiny")
        self.assertEqual(win.settings.layout_choice(), "auto")

    def test_a_damaged_or_missing_choice_in_the_settings_file_means_automatic(self):
        from gazewake_qt.window import LayoutSettings
        path = Path(STATE["tmp"].name) / "choice-d.ini"
        path.write_text("[layout]\nchoice=banana\n", encoding="utf-8")
        s = LayoutSettings(path)
        self.assertEqual(s.layout_choice(), "auto")
        s.set_layout_choice("standard")
        self.assertEqual(LayoutSettings(path).layout_choice(), "standard")
        s.set_layout_choice("nonsense")
        self.assertEqual(LayoutSettings(path).layout_choice(), "auto")
        self.assertEqual(LayoutSettings(Path(STATE["tmp"].name) / "choice-none.ini").layout_choice(), "auto")


# ------------------------------------------------------------------------------------------------------------------------------ the playback bar shrinks
class PlaybackBarShrinks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not HAVE_QT:
            raise unittest.SkipTest("needs PySide6")
        from gazewake_qt import appearance
        cls.app = qt_app()
        cls.tm = appearance.ThemeManager(cls.app, "light")

    def setUp(self):
        from PySide6.QtCore import Qt
        from qt_long_helpers import FakePlayer
        from gazewake_qt.controller import Controller
        from gazewake_qt.panels import PlaybackBar
        loaded = STATE["loaded"]
        self.player = FakePlayer(loaded.rec.frame_ms, auto=True)
        self.ctl = Controller(loaded.rec, player=self.player, tracks=loaded.tracks)
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        self.box = QWidget()                                                         # the bar lives in a dock of a window, never as a window itself: a top-level widget is held to
        self.box.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)         # the minimum of its layout (the wide form), a child to its minimumSizeHint (the narrow one)
        lay = QVBoxLayout(self.box)
        lay.setContentsMargins(0, 0, 0, 0)
        self.bar = PlaybackBar(self.ctl, self.tm)
        lay.addWidget(self.bar)

    def tearDown(self):
        self.box.close()
        self.ctl.close()
        self.box.deleteLater()

    def size_to(self, w, h=64):
        from qt_long_helpers import drain
        self.box.resize(w, h)
        self.box.show()
        drain(self.app, 3)
        self.assertEqual(self.bar.width(), w)

    def test_the_minimum_width_is_about_480_not_720_and_the_wide_form_needs_more(self):
        self.assertLessEqual(self.bar.minimumSizeHint().width(), 520, "narrow enough for a 640 pixel area (a 1280 x 720 screen at 200 %)")
        self.assertGreaterEqual(self.bar.minimumSizeHint().width(), 380, "(and not a number that hides something: the narrow form keeps play, the steps, the time, a slider and the speed)")
        self.assertGreater(self.bar.wide_need(), 600, "the whole bar, with the five chips and the frame number, needs more than the narrow one")
        self.assertGreater(self.bar.wide_need(), self.bar.minimumSizeHint().width() + 150)

    def test_wide_shows_the_chips_and_the_frame_number_narrow_shows_one_speed_button_and_the_labels_keep_their_text(self):
        self.size_to(1200)
        self.assertFalse(self.bar.is_narrow())
        self.assertTrue(self.bar.seg.isVisibleTo(self.bar) and self.bar.frame_label.isVisibleTo(self.bar))
        self.assertFalse(self.bar.speed_menu_btn.isVisibleTo(self.bar))
        self.ctl.seek_frame(7)
        self.assertTrue(self.bar.frame_label.text().startswith("frame 7"))
        self.size_to(self.bar.minimumSizeHint().width())
        self.assertTrue(self.bar.is_narrow())
        self.assertFalse(self.bar.seg.isVisibleTo(self.bar) or self.bar.frame_label.isVisibleTo(self.bar))
        self.assertTrue(self.bar.speed_menu_btn.isVisibleTo(self.bar))
        self.assertTrue(self.bar.frame_label.text().startswith("frame 7"), "the hidden label still carries its text (what reads it keeps working)")
        self.assertTrue(self.bar.time_label.toolTip().startswith("frame 7"), "and the frame number is in the tooltip of the time")
        self.size_to(self.bar.wide_need() + 1)
        self.assertFalse(self.bar.is_narrow(), "wide again")
        self.size_to(self.bar.wide_need() - 1)
        self.assertTrue(self.bar.is_narrow())

    def test_at_the_minimum_width_nothing_overlaps_and_nothing_is_cut_off(self):
        self.size_to(self.bar.minimumSizeHint().width(), self.bar.minimumSizeHint().height())
        parts = [self.bar.play_btn, self.bar.back_btn, self.bar.fwd_btn, self.bar.time_label, self.bar.total_label, self.bar.slider, self.bar.speed_menu_btn]
        boxes = []
        for w in parts:
            self.assertTrue(w.isVisibleTo(self.bar), w)
            g = w.geometry()
            self.assertTrue(self.bar.rect().contains(g), f"{w} {g} sticks out of the bar {self.bar.rect()}")
            self.assertGreaterEqual(g.width(), w.minimumSizeHint().width() - 1, f"{w} is squeezed below its own minimum")
            boxes.append((w, g))
        for i, (a, ga) in enumerate(boxes):
            for b, gb in boxes[i + 1:]:
                self.assertFalse(ga.intersects(gb), f"{a} {ga} and {b} {gb} overlap")
        self.assertGreaterEqual(self.bar.slider.width(), 80)

    def test_every_control_still_works_in_the_narrow_form_and_the_speed_menu_and_the_chips_agree(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.size_to(self.bar.minimumSizeHint().width())
        self.assertTrue(self.bar.is_narrow())
        QTest.mouseClick(self.bar.fwd_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(self.ctl.target_index, 1, "one frame forward")
        QTest.mouseClick(self.bar.back_btn, Qt.MouseButton.LeftButton)
        self.assertEqual(self.ctl.target_index, 0)
        QTest.mouseClick(self.bar.play_btn, Qt.MouseButton.LeftButton)
        self.assertTrue(self.ctl._intent_playing, "play")
        QTest.mouseClick(self.bar.play_btn, Qt.MouseButton.LeftButton)
        self.assertFalse(self.ctl._intent_playing, "pause")
        self.assertEqual([a.text() for a in self.bar.speed_menu.actions()], [f"{sp:g}\u00d7" for sp in (0.25, 0.5, 1.0, 1.5, 2.0)])
        self.assertTrue(self.bar.speed_actions[1.0].isChecked())
        self.bar.speed_actions[2.0].trigger()
        self.assertEqual(self.ctl.speed, 2.0, "a choice in the menu is the speed")
        self.assertEqual(self.bar.speed_menu_btn.text(), "2\u00d7")
        self.assertTrue(self.bar.speed_buttons[2.0].isChecked(), "the hidden chips follow")
        self.ctl.set_speed(0.5)
        self.assertTrue(self.bar.speed_actions[0.5].isChecked() and self.bar.speed_buttons[0.5].isChecked())
        self.assertEqual(self.bar.speed_menu_btn.text(), "0.5\u00d7")
        self.bar.slider.setValue(3)
        self.bar.slider.sliderMoved.emit(3)
        self.assertEqual(self.ctl.target_index, 3, "the slider")
        self.size_to(1200)
        self.bar.speed_buttons[1.5].click()
        self.assertEqual(self.ctl.speed, 1.5)
        self.assertTrue(self.bar.speed_actions[1.5].isChecked() and self.bar.speed_menu_btn.text() == "1.5\u00d7", "the menu follows the chips")

    def test_the_bar_in_a_window_does_not_hold_the_window_wide(self):
        from qt_long_helpers import FakePlayer
        from gazewake_qt.controller import Controller
        from gazewake_qt.window import MainWindow
        loaded = STATE["loaded"]
        ctl = Controller(loaded.rec, player=FakePlayer(loaded.rec.frame_ms, auto=True), tracks=loaded.tracks)
        win = MainWindow(loaded.rec, self.tm, settings_path=Path(STATE["tmp"].name) / "bar-window.ini", controller=ctl)
        win.screens_provider = lambda: S.parse_screen_spec("1280x720@2", taskbar=48)       # a 640 x 312 area: the compact layout without its side tabs
        win.apply_default_layout(compact=True)
        try:
            self.assertLess(win.minimumSizeHint().width(), 600, "the window of the compact layout can be narrower than 600 logical pixels")
        finally:
            win.close()
            ctl.close()
            win.deleteLater()


# ------------------------------------------------------------------------------------------------------------------------------ the window on a grid of available areas
GRID_WIDTHS = list(range(800, 2561, 64))                  # logical width of the available area: 28 values
GRID_HEIGHTS = list(range(480, 1441, 40))                 # logical height: 25 values
GRID_SCALES = (1.0, 1.25, 1.5, 2.0)                       # the scale at scale 1 runs the whole grid (700 cells), the others every other width and height (a layout does not depend on the scale: the areas are logical)
NAMED_AREAS = {"1920x1080@1": (1920, 1032), "1920x1080@1.25": (1536, 816), "1600x900@1": (1600, 852), "1440x900@1": (1440, 852), "1366x768@1.25": (1093, 566),
               "1366x768@1.5": (911, 464), "1280x720@1.5": (853, 432), "2560x1440@1": (2560, 1392), "2560x1440@1.5": (1707, 912), "3840x2160@2": (1920, 1032)}
CORNER_AREAS = {"1280x720@2": (640, 312), "1366x768@2": (683, 336), "568x415": (568, 415), "560x415": (560, 415), "568x400": (568, 400)}      # the last three: the limit itself, and clearly below it in width and in height
DOCUMENTED_LIMIT = (570, 420)                             # the compact layout needs about 568 x 415 logical pixels of outer size (the window with its frame): below that no layout fits
GRID_TIMEOUT_S = 420


def run_grid(scale: float, cells: list) -> ChildResult:
    """One child that starts a NEW window for each (w, h) of `cells` (available areas in logical pixels) on a fake screen, as the program starts it, and measures it."""
    folder = Path(tempfile.mkdtemp(prefix="gw_grid_", dir=STATE["tmp"].name))
    config = {"synchronousWindowSystemEvents": False, "windowFrameMargins": True,
              "screens": [{"name": "S", "x": 0, "y": 0, "width": 9000, "height": 6000, "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}
    (folder / "screens.json").write_text(json.dumps(config), encoding="utf-8")
    (folder / "cells.json").write_text(json.dumps({"cells": [list(c) for c in cells]}), encoding="utf-8")
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen:configfile=screens.json"
    env["QT_SCALE_FACTOR"] = str(scale)
    env.pop("GAZEWAKE_QT_SCREEN", None)
    out = folder / "out.json"
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(PROBE), STATE["zip"], str(out), "grid", str(folder / "cells.json")]
    t0 = time.perf_counter()
    child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=str(folder), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    STATE["children"].append(child)
    try:
        text, _ = child.communicate(timeout=GRID_TIMEOUT_S)
        data = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else None
        return ChildResult(child.returncode, text.decode("utf-8", "replace"), False, time.perf_counter() - t0, data)
    except subprocess.TimeoutExpired:
        kill_tree(child)
        text, _ = child.communicate(timeout=20)
        return ChildResult(None, text.decode("utf-8", "replace"), True, time.perf_counter() - t0)


def min_outer_of(cell) -> tuple:
    """The smallest outer size that the window of this cell says it can be (its own minimum size hint and the frame of 16 x 40 that a real window has)."""
    return cell["min_hint"][0] + FRAME_W, cell["min_hint"][1] + FRAME_H


def cell_problems(cell) -> list | None:
    """What is wrong with this cell's window, in words; [] when nothing; None when the window's own minimum size is bigger than the area (it cannot fit, which is not a fault of
    the layout but the documented limit)."""
    if "error" in cell:
        return [f"an exception: {cell['error']}"]
    w, h = cell["w"], cell["h"]
    mw, mh = min_outer_of(cell)
    if mw > w or mh > h:
        return None
    out = []
    x, y, ow, oh = cell["outer"]
    if not (x >= 0 and y >= 0 and x + ow <= w and y + oh <= h):
        out.append(f"the window with its frame {cell['outer']} is not inside the area {w} x {h}")
    if cell["timeline_rows_bottom"] > cell["timeline"][3]:
        out.append(f"the timeline's rows end at {cell['timeline_rows_bottom']} but it is only {cell['timeline'][3]} high: {cell['timeline_rows_bottom'] - cell['timeline'][3]} pixels cut off")
    vw, vh = cell["video_view_min"]
    if cell["video"][2] < vw or cell["video"][3] < vh:
        out.append(f"the video {cell['video'][2]} x {cell['video'][3]} is smaller than its own minimum {vw} x {vh}")
    if cell["mode"] == "standard" and cell["video"][3] < 260:
        out.append(f"the standard layout's video is only {cell['video'][3]} pixels high")
    if cell["playback"][3] < cell["playback_min_h"] or cell["playback"][2] < cell["playback_min_w"]:
        out.append(f"the playback bar {cell['playback']} is cut ({cell['playback_min_w']} x {cell['playback_min_h']} needed)")
    for name in ("video", "timeline", "playback"):
        bx, by, bw, bh = cell[name]
        if not (bx >= 0 and by >= 0 and bx + bw <= w and by + bh <= h):
            out.append(f"the {name} {cell[name]} is not inside the area")
    return out


class WindowOnAGridOfScreens(unittest.TestCase):
    """The REAL main window (child processes, the start path of the program, a fake screen whose available area is w x h logical pixels), for every width from 800 to 2560
    in steps of 64 and every height from 480 to 1440 in steps of 40 (scale 1; every other step at the scales 1.25, 1.5 and 2, because an area is in logical pixels and a
    layout does not depend on the scale), and for the named laptop screens. A cell whose window cannot be as small as the area (its own minimum size is bigger) is the documented
    corner, not a pass: it is counted and listed. Everything else must have the window inside the area, every timeline row in view, a usable video and an uncut playback bar.
    THESE TESTS FAIL ON THE COMMITTED CODE of cc73f59 (see the top of this file)."""

    def setUp(self):
        if not HAVE_QT:
            self.skipTest("needs PySide6")

    def judge(self, scale, widths, heights):
        named = {f"{k} (the area {v[0]} x {v[1]})": v for k, v in NAMED_AREAS.items()}
        corner = {f"{k} ({v[0]} x {v[1]})": v for k, v in CORNER_AREAS.items()}
        grid = [(w, h) for w in widths for h in heights]
        cells = grid + list(NAMED_AREAS.values()) + list(CORNER_AREAS.values())
        child = run_grid(scale, cells)
        self.assertFalse(child.timed_out, f"scale {scale}: the child did not finish within {GRID_TIMEOUT_S} s and was killed:\n{child.text[-1500:]}")
        self.assertEqual(child.returncode, 0, f"scale {scale}: exit code {child.returncode}:\n{child.text[-2500:]}")
        self.assertIsNotNone(child.data, child.text[-1500:])
        self.assertEqual(child.data["platform"], "offscreen")
        self.assertEqual(len(child.data["cells"]), len(cells))
        problems, cannot = [], []
        for cell in child.data["cells"]:
            p = cell_problems(cell)
            if p is None:
                cannot.append((cell["w"], cell["h"]))
            elif p:
                problems.append((cell["w"], cell["h"], cell["mode"], p))
        self.assertEqual(problems, [], f"scale {scale}: {len(problems)} of {len(cells)} areas have a window that is cut or outside (the first ones): {problems[:6]}")
        for name, (w, h) in named.items():
            cell = next(c for c in child.data["cells"] if (c["w"], c["h"]) == (w, h))
            self.assertNotIn((w, h), cannot, f"{name}: the window cannot be as small as this area (its minimum is {min_outer_of(cell)})")
        return child.data, cannot

    def test_scale_1_every_width_and_height_of_the_grid_and_the_named_screens(self):
        data, cannot = self.judge(1.0, GRID_WIDTHS, GRID_HEIGHTS)
        by_area = {(c["w"], c["h"]): c for c in data["cells"]}
        self.assertEqual(by_area[(1920, 1032)]["mode"], "standard", "1920 x 1080 at 100 %: the standard layout, at its default size")
        self.assertEqual(by_area[(2560, 1392)]["mode"], "standard")
        self.assertEqual(by_area[(1920, 1032)]["geometry"][2:], [1480, 940])
        for name in ("1920x1080@1.25", "1600x900@1", "1440x900@1", "1366x768@1.25", "1366x768@1.5", "1280x720@1.5", "2560x1440@1.5"):
            self.assertEqual(by_area[NAMED_AREAS[name]]["mode"], "compact", f"{name}: the area is shorter than the standard layout's real need")
        corner = CORNER_AREAS
        self.assertEqual(sorted(cannot), sorted([corner["1280x720@2"], corner["1366x768@2"], corner["560x415"], corner["568x400"]]),
                         "the areas that cannot hold the window are exactly the ones below the documented limit")
        for k in ("1280x720@2", "1366x768@2"):
            c = by_area[CORNER_AREAS[k]]
            mw, mh = min_outer_of(c)
            self.assertLessEqual(mw, c["w"], f"{k}: the width fits now (the playback bar shrank: the window needs {mw} of {c['w']})")
            self.assertGreater(mh, c["h"], f"{k}: the height does not: the window needs {mh} of {c['h']} logical pixels")
        for c in data["cells"]:
            if c["w"] >= DOCUMENTED_LIMIT[0] and c["h"] >= DOCUMENTED_LIMIT[1]:
                self.assertNotIn((c["w"], c["h"]), cannot, f"{c['w']} x {c['h']} is above the documented limit {DOCUMENTED_LIMIT} and must fit")
        print(f"\n   grid at scale 1: {len(data['cells'])} areas, {sum(1 for c in data['cells'] if c['mode'] == 'standard')} standard, {sum(1 for c in data['cells'] if c['mode'] == 'compact')} compact, "
              f"{len(cannot)} below the documented limit {sorted(cannot)}", file=sys.stderr)

    def test_scale_1_25_1_5_and_2_every_other_width_and_height(self):
        for scale in GRID_SCALES[1:]:
            with self.subTest(scale=scale):
                self.judge(scale, GRID_WIDTHS[::2], GRID_HEIGHTS[::2])


# ------------------------------------------------------------------------------------------------------------------------------ the loading bar: real progress, never back, cancel
IMU_STAGE = "Reading the movement (IMU) table"            # what data.load says while the IMU table is read (the stage's text; the pieces add " - 37 %")


class LoadingProgress(unittest.TestCase):
    """The bar of the loading window. The IMU table is parsed in pieces and the bar moves after every piece by the REAL share of its bytes (no estimate from the clock is left);
    it never goes back; a cancel in the table is answered within one piece. A piece is held with an Event, never with a sleep."""

    @classmethod
    def setUpClass(cls):
        if not HAVE_QT:
            raise unittest.SkipTest("needs PySide6")
        cls.app = qt_app()

    def setUp(self):
        from gazewake_qt import data, loader
        self.data, self.loader_mod = data, loader
        self.old_chunk, self.old_cells = data.IMU_CHUNK_BYTES, data.IMU_PIECE_CELLS
        self.real_parse = data.signal_files.parse_signals
        self.gate = threading.Event()

    def tearDown(self):
        self.gate.set()
        self.data.IMU_CHUNK_BYTES, self.data.IMU_PIECE_CELLS = self.old_chunk, self.old_cells
        self.data.signal_files.parse_signals = self.real_parse
        for t in threading.enumerate():
            if t.name.startswith("gazewake-load"):
                t.join(10)

    def small_pieces(self, n=6):
        """Make the IMU table of the 60 second export come in about `n` pieces."""
        size = {k.lower(): v for k, v in self.member_sizes(STATE["zip60"]).items()}["imu.csv"]
        self.data.IMU_CHUNK_BYTES = max(5_000, size // n)

    @staticmethod
    def member_sizes(path):
        import zipfile
        with zipfile.ZipFile(path) as zf:
            return {i.filename.rsplit("/", 1)[-1]: i.file_size for i in zf.infolist() if not i.is_dir()}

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

    # ---- what data.load reports
    def test_data_load_reports_the_imu_table_after_every_piece_by_the_real_share_of_its_bytes_and_asks_cancelled_before_every_piece(self):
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
        self.data.load_all(STATE["zip60"], progress=lambda f, t, r, b: reports.append((f, t, r, b, len(asks))), cancelled=cancelled)
        imu = [i for i, x in enumerate(reports) if x[1].startswith(IMU_STAGE)]
        self.assertGreaterEqual(len(parses), 4, "the table came in several pieces")
        self.assertEqual(len(imu), len(parses) + 1, "one report for the start of the stage and one after every piece")
        self.assertEqual(imu, list(range(imu[0], imu[0] + len(imu))), "and they follow one another")
        first, mine = reports[imu[0]], [reports[i] for i in imu]
        self.assertEqual(first[1], IMU_STAGE, "the start of the stage has no percentage")
        shares = [int(x[1].rsplit(" - ", 1)[1].rstrip(" %")) for x in mine[1:]]
        self.assertEqual(shares, sorted(set(shares)), f"each piece moves the share forward: {shares}")
        self.assertEqual(shares[-1], 100, "the last piece is the whole table")
        self.assertTrue(all(b - a <= 100 // len(parses) + 12 for a, b in zip([0] + shares, shares)), f"the steps are about one piece each: {shares}")
        fr = [x[0] for x in mine]
        self.assertTrue(all(b > a for a, b in zip(fr, fr[1:])), f"the bar's fraction moves with every piece: {fr}")
        self.assertTrue(all(b >= a for a, b in zip([x[2] for x in mine], [x[2] for x in mine][1:])), "rows read never go down")
        self.assertTrue(all(b > a for a, b in zip([x[3] for x in mine], [x[3] for x in mine][1:])), "bytes read go up with every piece")
        after = reports[imu[-1] + 1]
        self.assertEqual(after[1], "Preparing the signals")
        self.assertAlmostEqual(after[0], fr[-1], places=9, msg="the end of the table is where the next stage starts: the bar does not jump at the end of the phase")
        self.assertLess(fr[0], fr[-1])
        self.assertEqual(after[4] - first[4], len(parses) + 1, "cancelled() is asked once before each piece and once before the next step")
        self.assertEqual([p - first[4] for p in parses], list(range(1, len(parses) + 1)), "... and each ask comes before its piece is parsed")

    def test_no_imu_stage_percentages_without_an_imu_table_or_when_the_imu_table_is_not_wanted(self):
        for label, path, options in (("no table", STATE["zip_no_imu"], {}), ("imu=False", STATE["zip60"], {"imu": False})):
            with self.subTest(case=label):
                loader, events = self.start(path, **options)
                loader.start()
                self.assertTrue(self.pump(lambda: loader.wait(0.01), 60))
                self.pump(lambda: loader.result is not None and events and events[-1][0] == 1.0, 5)
                self.assertTrue(all(" %" not in e[1] for e in events), label)
                allf = [e[0] for e in events]
                self.assertTrue(allf and all(b >= a for a, b in zip(allf, allf[1:])) and allf[-1] == 1.0, label)
        self.assertEqual([t.name for t in threading.enumerate() if "pace" in t.name], [], "no pacing thread exists any more")

    # ---- the bar
    def test_the_bar_moves_in_real_steps_through_the_imu_table_never_goes_back_and_reaches_the_end(self):
        self.small_pieces(8)
        loader, events = self.start(STATE["zip60"])
        loader.start()
        self.assertTrue(self.pump(lambda: loader.wait(0.01), 120))
        self.pump(lambda: loader.result is not None and events and events[-1][1] == "Done", 10)
        imu = [e for e in events if e[1].startswith(IMU_STAGE)]
        self.assertGreater(len({round(e[0], 6) for e in imu}), 5, "the bar advances in more than five steps while the table is read")
        allf = [e[0] for e in events]
        self.assertTrue(all(b >= a for a, b in zip(allf, allf[1:])), "the bar never goes back, over the whole load")
        self.assertEqual(allf[-1], 1.0)
        self.assertEqual(events[-1][1], "Done")
        self.assertIsNone(loader.error)
        self.assertEqual([t.name for t in threading.enumerate() if t.name == "gazewake-load-pace"], [], "there is no pacing thread")

    def test_the_bar_never_goes_back_when_a_lower_fraction_is_reported_after_a_higher_one(self):
        from unittest import mock
        loader, seen = self.start(STATE["zip60"])
        for f, text in ((0.20, "a"), (0.50, "b"), (0.30, "c"), (0.90, "d"), (0.10, "e"), (1.0, "f"), (0.0, "g")):
            loader._emit_progress(f, text, 1, 1)
        self.assertEqual([e[0] for e in seen], [0.2, 0.5, 0.5, 0.9, 0.9, 1.0, 1.0], "a lower fraction after a higher one is held at the higher one")
        self.assertEqual([e[1] for e in seen], list("abcdefg"), "while the text of the newer report is shown")
        loader2, seen2 = self.start(STATE["zip60"])

        def fake_load_all(zip_path, **options):                                    # a reader whose reports come out of order (the estimate and the real report could cross once)
            for f in (0.4, 0.2, 0.7, 0.6, 0.65):
                options["progress"](f, "x", 1, 1)
            return object()
        with mock.patch.object(self.data, "load_all", fake_load_all):
            loader2.start()
            self.assertTrue(loader2.wait(30))
        self.pump(None, 0.1)
        self.assertEqual([e[0] for e in seen2], [0.4, 0.4, 0.7, 0.7, 0.7], "also through the worker thread")

    # ---- cancel
    def test_cancel_during_the_imu_table_returns_at_once_emits_nothing_more_and_the_worker_ends_within_one_piece(self):
        self.small_pieces(6)
        calls, entered = self.hold_first_piece()
        loader, events = self.start(STATE["zip60"])
        loader.start()
        self.assertTrue(self.pump(entered.is_set), "the first piece of the IMU table is being parsed")
        t0 = time.perf_counter()
        loader.cancel()
        took = time.perf_counter() - t0
        self.assertLess(took, 1.0, "cancel() answers at once, whatever the worker is doing")
        self.assertTrue(loader.is_cancelled)
        self.pump(None, 0.1)                                                      # what was queued before the cancel is delivered now; nothing new may come
        seen = len(events)
        self.gate.set()                                                           # the held piece finishes ...
        self.assertTrue(loader.wait(60), "... and the worker ends: it asked cancelled() before the next piece")
        self.pump(None, 0.05)
        self.assertEqual(len(calls), 1, "no second piece was started after the cancel: the cancel was answered within one piece")
        self.assertEqual(len(events), seen, "nothing was emitted after cancel() returned")
        self.assertIsNone(loader.result)
        self.assertIsNone(loader.error)

    def test_a_cancel_before_the_imu_table_and_a_cancel_at_the_end_are_harmless(self):
        loader, events = self.start(STATE["zip60"])
        loader.cancel()
        loader.start()
        self.assertTrue(loader.wait(60))
        self.assertEqual(events, [])
        done, events2 = self.start(STATE["zip"])
        done.start()
        self.assertTrue(done.wait(60))
        done.cancel()
        done.cancel()
        self.assertIsNotNone(done.result)

    def test_the_loading_window_shows_the_percentage_of_the_table_and_closing_it_during_the_table_ends_the_worker(self):
        from gazewake_qt.window import LoadWindow
        self.small_pieces(6)
        calls, entered = self.hold_first_piece()
        win = LoadWindow(STATE["zip60"], None)
        abandoned, texts = [], []
        win.abandoned.connect(lambda: abandoned.append(1))
        win.loader.progress.connect(lambda *a: texts.append(win.stage.text()))     # (after the window's own slot: the text is the window's by then)
        win.start()
        self.assertTrue(self.pump(entered.is_set))
        self.assertTrue(self.pump(lambda: win.stage.text() == IMU_STAGE, 10), f"the first piece is being parsed: the stage is named, no percentage yet ({win.stage.text()!r})")
        self.gate.set()
        self.assertTrue(self.pump(lambda: any(" - " in t and t.endswith("%") for t in texts), 30), f"a piece is done: the window says how much of the table: {texts[-3:]}")
        win.close()
        self.assertEqual(abandoned, [1])
        self.assertTrue(win.loader.wait(60), "the worker ended")
        self.assertTrue(win.loader.is_cancelled)
        win.deleteLater()


# ------------------------------------------------------------------------------------------------------------------------------ small pieces of the IMU table give the table of the big ones
class ImuPiecesAreTheSameTable(unittest.TestCase):
    """The IMU table is parsed in small pieces now (so that the bar has a real step after each); what comes out must be what the big pieces gave (4,000,000 numbers each, which is
    what the code did before): the same tracks, the same numbers, the same notes. Pieces are parsed independently, so the cases that could differ are made on purpose: a column that
    is blank for the first stretch, text late in a column, a timing gap at a piece boundary, irregular times."""

    @classmethod
    def setUpClass(cls):
        if not HAVE_QT:
            raise unittest.SkipTest("needs PySide6")

    def setUp(self):
        from gazewake_qt import data
        self.data = data
        self.real_parse = data.signal_files.parse_signals
        self.parses = []

        def parse(*args, **kwargs):
            if kwargs.get("name") == "imu":
                self.parses.append(len(args[0]))
            return self.real_parse(*args, **kwargs)
        data.signal_files.parse_signals = parse

    def tearDown(self):
        self.data.signal_files.parse_signals = self.real_parse

    def variant(self, name, edit):
        """A copy of the 60 second export whose imu.csv went through `edit(header, rows) -> (header, rows)` (the video stays stored, as it must)."""
        import zipfile
        dst = Path(STATE["tmp"].name) / f"imu-{name}.zip"
        with zipfile.ZipFile(STATE["zip60"]) as src, zipfile.ZipFile(dst, "w") as zo:
            for info in src.infolist():
                body = src.read(info.filename)
                if info.filename.endswith("imu.csv"):
                    lines = body.decode("utf-8").split("\n")
                    head, rows = edit(lines[0], [ln for ln in lines[1:] if ln.strip()])
                    body = (head + "\n" + "\n".join(rows) + "\n").encode("utf-8")
                zo.writestr(info, body)
        return str(dst)

    def start_ns(self, path):
        import zipfile
        with zipfile.ZipFile(path) as zf:
            name = next(n for n in zf.namelist() if n.endswith("info.json"))
            return json.loads(zf.read(name))["start_time"]

    def both(self, path):
        """(tracks, notes, pieces parsed) with small pieces, and the same with the big pieces (what the code did before)."""
        start = self.start_ns(path)
        self.parses.clear()
        small = self.data._imu_tracks(path, start, cells=20_000)
        n_small = len(self.parses)
        self.parses.clear()
        big = self.data._imu_tracks(path, start, cells=4_000_000)
        return small, big, n_small, len(self.parses)

    def assert_same(self, a, b, label):
        (ta, na), (tb, nb) = a, b
        self.assertEqual(na, nb, f"{label}: notes")
        self.assertEqual([t.id for t in ta], [t.id for t in tb], f"{label}: tracks")
        for x, y in zip(ta, tb):
            self.assertEqual((x.group, x.label, x.unit, x.kind, x.dt_ms, x.source, x.align, x.description), (y.group, y.label, y.unit, y.kind, y.dt_ms, y.source, y.align, y.description), f"{label}: {x.id}")
            self.assertEqual(x.t_ms.tobytes(), y.t_ms.tobytes(), f"{label}: {x.id} times")
            self.assertEqual(x.v.tobytes(), y.v.tobytes(), f"{label}: {x.id} values")

    def test_a_plain_table_in_many_small_pieces_is_the_table_in_one_big_piece(self):
        small, big, n_small, n_big = self.both(STATE["zip60"])
        self.assertGreaterEqual(n_small, 5, "several small pieces")
        self.assertEqual(n_big, 1)
        self.assertEqual(len(small[0]), 13)
        self.assert_same(small, big, "plain")

    def test_a_column_that_is_blank_for_the_first_stretch_is_not_lost(self):
        def blank(head, rows):
            out = []
            for i, ln in enumerate(rows):
                if i < 2500:                                                      # longer than a small piece (1,000 rows): the first pieces see no number in this column
                    cells = ln.split(",")
                    cells[5] = ""
                    ln = ",".join(cells)
                out.append(ln)
            return head, out
        path = self.variant("blank", blank)
        small, big, n_small, n_big = self.both(path)
        self.assertEqual(len(big[0]), 13, "the one-piece read has the column")
        self.assertEqual(len(small[0]), 13, "so has the read in small pieces: the pieces disagreed and the table was read again as before")
        self.assert_same(small, big, "blank first stretch")
        self.assertGreater(n_small, 6, "(it was read twice: once in small pieces, once in big ones)")

    def test_text_late_in_a_column_drops_the_column_as_before(self):
        def late(head, rows):
            rows = list(rows)
            cells = rows[4500].split(",")
            cells[6] = "abc"
            rows[4500] = ",".join(cells)
            return head, rows
        path = self.variant("late", late)
        small, big, n_small, n_big = self.both(path)
        self.assertEqual(len(big[0]), 12)
        self.assert_same(small, big, "text late")

    def test_a_gap_that_is_not_a_whole_step_at_a_piece_boundary_and_irregular_times_give_the_same_table(self):
        def odd_gap(head, rows):
            out = []
            for i, ln in enumerate(rows):
                if i >= 1000:
                    cells = ln.split(",")
                    cells[2] = str(int(cells[2]) + 3_700_000)
                    ln = ",".join(cells)
                out.append(ln)
            return head, out

        def jitter(head, rows):
            import random
            rnd = random.Random(3)
            out = []
            for ln in rows:
                cells = ln.split(",")
                cells[2] = str(int(cells[2]) + rnd.randint(-2_000_000, 2_000_000))
                out.append(",".join(cells))
            return head, out
        for name, edit in (("odd_gap", odd_gap), ("jitter", jitter)):
            small, big, n_small, n_big = self.both(self.variant(name, edit))
            self.assert_same(small, big, name)
            self.assertEqual({(t.kind, t.dt_ms) for t in small[0]}, {("line", None)}, "(an IMU table is always lines: the parser gives no spacing to data that come faster than every 5 seconds)")

    def test_the_progress_callback_gets_the_real_bytes_after_each_piece_and_a_cancel_stops_before_the_next_piece(self):
        start = self.start_ns(STATE["zip60"])
        got = []
        self.data._imu_tracks(STATE["zip60"], start, None, lambda read, whole, rows: got.append((read, whole, rows)), cells=20_000)
        self.assertEqual(len(got), len(self.parses))
        self.assertTrue(all(b[0] > a[0] and b[2] > a[2] for a, b in zip(got, got[1:])), got)
        self.assertEqual({g[1] for g in got}, {got[0][1]}, "the size of the table is the same in every report")
        self.assertEqual(got[-1][0], got[-1][1], "the last piece is the whole table")
        self.assertIn(got[-1][2], (6000, 6001), "rows of a 60 second table at 100 Hz")
        self.parses.clear()
        asks = []

        def check():
            asks.append(1)
            if len(asks) == 3:
                raise self.data.LoadCancelled()
        with self.assertRaises(self.data.LoadCancelled):
            self.data._imu_tracks(STATE["zip60"], start, check, None, cells=20_000)
        self.assertEqual(len(self.parses), 2, "the cancel was answered before the third piece: two pieces were parsed, not six")


# ------------------------------------------------------------------------------------------------------------------------------ the headless screen is named, never a hidden default
class OffscreenScreenIsChosenNotDefaulted(unittest.TestCase):
    """`appearance.prepare_offscreen()` used to put GAZEWAKE_QT_SCREEN=2560x1440 into the environment, so that every headless run and every test behaved as on a big screen and none
    could say anything about a small one. Now it leaves the variable alone unless the caller names a screen; the self test names its own."""

    @classmethod
    def setUpClass(cls):
        if not HAVE_QT:
            raise unittest.SkipTest("needs PySide6")

    def setUp(self):
        self.saved = {k: os.environ.get(k) for k in ("GAZEWAKE_QT_SCREEN", "QT_QPA_PLATFORM")}
        os.environ.pop("GAZEWAKE_QT_SCREEN", None)

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_prepare_offscreen_sets_no_screen_unless_the_caller_names_one(self):
        from gazewake_qt import appearance
        appearance.prepare_offscreen()
        self.assertEqual(os.environ.get("QT_QPA_PLATFORM"), "offscreen")
        self.assertNotIn("GAZEWAKE_QT_SCREEN", os.environ, "no hidden default: the windows are fitted to the platform's own screen")
        os.environ["GAZEWAKE_QT_SCREEN"] = "1366x768@1.5"
        appearance.prepare_offscreen()
        self.assertEqual(os.environ["GAZEWAKE_QT_SCREEN"], "1366x768@1.5", "what the environment says is kept")
        appearance.prepare_offscreen(screen="1920x1080@1.25")
        self.assertEqual(os.environ["GAZEWAKE_QT_SCREEN"], "1920x1080@1.25", "what the caller asks for wins over the environment")
        appearance.prepare_offscreen(screen="")
        self.assertEqual(os.environ["GAZEWAKE_QT_SCREEN"], "1920x1080@1.25", "an empty request is no request")
        self.assertFalse(hasattr(appearance, "OFFSCREEN_SCREEN"), "the old default is gone")

    def test_the_windows_screens_are_the_platforms_own_without_the_variable_and_the_virtual_one_with_it(self):
        from gazewake_qt import window
        qt_app()
        os.environ.pop("GAZEWAKE_QT_SCREEN", None)
        real = window.screen_infos()
        self.assertEqual([i.name for i in real], [i.name for i in window.real_screen_infos()])
        os.environ["GAZEWAKE_QT_SCREEN"] = "1366x768@1.5"
        virtual = window.screen_infos()
        self.assertEqual((len(virtual), virtual[0].name, virtual[0].dpr, virtual[0].geometry.w), (1, "virtual", 1.5, 911))
        os.environ["GAZEWAKE_QT_SCREEN"] = "not a size"
        self.assertEqual([i.name for i in window.screen_infos()], [i.name for i in real], "a variable that is not a size is no screen")

    def test_the_self_test_names_its_own_screen_by_argument_then_variable_then_a_big_default(self):
        from gazewake_qt import appearance
        self.assertEqual(appearance.selftest_screen(), appearance.SELFTEST_SCREEN)
        self.assertEqual(appearance.SELFTEST_SCREEN, "2560x1440")
        os.environ["GAZEWAKE_QT_SCREEN"] = "1366x768@1.25"
        self.assertEqual(appearance.selftest_screen(), "1366x768@1.25")
        self.assertEqual(appearance.selftest_screen("1280x720@1.5"), "1280x720@1.5")
        import inspect
        from gazewake_qt import selftest
        self.assertIn("screen", inspect.signature(selftest.run).parameters)
        self.assertIn("selftest_screen(screen)", inspect.getsource(selftest.run), "the self test asks `appearance.selftest_screen` for its screen")

    def test_the_command_line_takes_a_screen_for_the_self_test_and_refuses_one_that_is_not_a_size(self):
        from gazewake_qt import __main__ as entry
        import contextlib
        import io
        for bad in ("banana", "80x25", "1920x1080@50", ""):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as ctx:                    # (argparse prints its complaint: kept out of the test output)
                entry.main(["--selftest", "--zip", STATE["zip"], "--screen", bad])
            self.assertEqual(ctx.exception.code, 2, bad)
            self.assertIn("--screen", err.getvalue(), bad)


# ------------------------------------------------------------------------------------------------------------------------------ the probe cleans up after itself
class ProbeLeavesNothingBehind(unittest.TestCase):
    def test_one_probe_run_removes_every_folder_it_made_in_the_temp_folder(self):
        if not HAVE_QT:
            self.skipTest("needs PySide6")
        before = {p.name for p in Path(tempfile.gettempdir()).glob("gw_probe_*")}
        child = run_probe("1366x768", 1.5, "start")
        self.assertFalse(child.timed_out, child.text[-1500:])
        self.assertEqual(child.returncode, 0, child.text[-1500:])
        left = {p.name for p in Path(tempfile.gettempdir()).glob("gw_probe_*")} - before
        self.assertEqual(left, set(), "the probe used to leave one gw_probe_ folder behind per run")


if __name__ == "__main__":
    unittest.main()
