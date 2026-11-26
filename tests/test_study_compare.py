"""Tests of the "Compare values" window (gazewake_qt/study_compare.py) and its pictures (study_charts.py). Every per-minute table is made up while the tests
run: days in 2031, participants P01 and so on, no places, no identifiers. The expected numbers are worked out by hand from the rules by which the made-up
values are written (see `plain_table`), not taken from the code under test.

Qt runs on the offscreen platform only: no window is ever shown on the real desktop, no real mouse or key input is sent to the system (events are made here and
handed to widgets of this process), the save dialog is replaced, and the waits for the worker thread use threading.Event (QTest.qWait would not let it run).
PICTURES: every tab is drawn in the light and the dark theme. With the environment variable GAZEWAKE_STUDY_SHOTS set to a folder they are saved there as
compare_*.png, to be looked at; without it they go into a temporary folder.

Run (default Python: the rules about the files run, the Qt tests skip):   python -I -B -X utf8 tests/test_study_compare.py
Run (the virtual environment of the desktop app, everything):             <venv>/Scripts/python.exe -I -B -X utf8 tests/test_study_compare.py
"""
import ast
import math
import os
import random
import re
import sys
import tempfile
import threading
import time
import unittest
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

from gazewake import timeutil, urbanheat  # noqa: E402
from gazewake_qt import study_corrections, study_stats, study_table  # noqa: E402
from gazewake_qt.study_model import StudyInfo, StudySettings, StudyTable, TableParticipant  # noqa: E402

NS = 1_000_000_000
DAY = "2031-03-04"
T0 = timeutil.iso_to_ns("2031-03-04T08:00:00Z") // NS            # 09:00 in Vienna (one hour ahead of UTC in March)
SHOTS_VARIABLE = "GAZEWAKE_STUDY_SHOTS"
SPEED, HEART, STEPS, AIR = "gps_speed_ms", "emp_hr_clean", "emp_steps", "atmo_temp_c"
# 22 measurements with the long names of the real table: the usual 13 and 9 more
MANY = study_stats.DEFAULT_OVERVIEW + ("emp_hr_bpm", "emp_activity_counts", "emp_prv_rmssd_ms", "atmo_pm1", "atmo_tvoc_index", "ref_cglo_wm2",
                                       "neon_n_saccades", "neon_fixation_azimuth_mean_deg", "neon_saccade_peak_velocity_mean_px_s")
STATE: dict = {}


def setUpModule():
    STATE["tmp"] = tempfile.TemporaryDirectory(prefix="gw_study_compare_")
    STATE["dir"] = Path(STATE["tmp"].name)
    STATE["env"] = mock.patch.dict(os.environ, {"GAZEWAKE_HOME": str(STATE["dir"] / "home"), "GAZEWAKE_QT_SCREEN": "2560x1440"})
    STATE["env"].start()


def tearDownModule():
    STATE["env"].stop()
    STATE["tmp"].cleanup()


_COUNTER = [0]


def fresh(name: str) -> Path:
    _COUNTER[0] += 1
    return STATE["dir"] / f"{_COUNTER[0]:03d}_{name}"


# ------------------------------------------------------------------------------------------------------------------------------ made-up tables
def start_of(k: int) -> int:
    """The first minute of the walk of participant number k (0 is P01): 09:00, 10:00, ... local time."""
    return T0 + k * 3600


def row(pid: str, minute_s: int, phase: str = "walk", **values) -> dict:
    r = {c.name: None for c in study_table.COLUMNS}
    r.update(participant=pid, date=DAY, phase=phase, time_utc=timeutil.ns_to_iso(minute_s * NS, precision="s"),
             time_local=timeutil.ns_to_iso((minute_s + 3600) * NS, precision="s")[:-1] + "+01:00")
    r.update(values)
    return r


def table_of(rows: list) -> StudyTable:
    people = [TableParticipant(pid, DAY) for pid in dict.fromkeys(r["participant"] for r in rows)]
    return StudyTable(list(study_table.COLUMNS), rows, people)


#        pid: walk minutes, heart rate per minute, steps per minute
PLAN = {"P01": (12, 1, -1), "P02": (12, -1, 1), "P03": (12, 1, 0), "P04": (8, 1, -1)}


def plain_table() -> StudyTable:
    """In the walk, minute i: speed 1 + i/100, heart rate 100 + a*i, steps 50 + b*i, air temperature 10 + i (warming up in the first 3 minutes).
    So with speed the heart rate goes up for P01 and P03 (+1) and down for P02 (-1); steps go the other way and never change for P03; P04 has only 8
    minutes. Two minutes before and after the walk have no speed, and values that break the order."""
    rows = []
    for k, (pid, (n, heart, steps)) in enumerate(PLAN.items()):
        start = start_of(k)
        for i in (-2, -1):
            rows.append(row(pid, start + 60 * i, "pre", emp_hr_clean=200.0 + i, emp_steps=10.0, atmo_temp_c=5.0))
        for i in range(n):
            rows.append(row(pid, start + 60 * i, gps_speed_ms=1.0 + i / 100, emp_hr_clean=100.0 + heart * i, emp_steps=50.0 + steps * i,
                            atmo_temp_c=10.0 + i, atmo_warmup=1 if i < 3 else 0))
        for i in (n, n + 1):
            rows.append(row(pid, start + 60 * i, "post", emp_hr_clean=60.0 - i, emp_steps=10.0, atmo_temp_c=30.0))
    return table_of(rows)


def lively_table(people: int = 5, walk: int = 26, seed: int = 5, names: tuple = study_stats.DEFAULT_OVERVIEW) -> StudyTable:
    """Values that look like walks, for the pictures: some go together, some do not, some are missing. The last participant has few minutes of speed."""
    rnd = random.Random(seed)
    rows = []
    for k in range(people):
        pid, start = f"P{k + 1:02d}", T0 + k * 1800
        way = -1 if k % 4 == 3 else 1
        for i in range(walk + 10):
            m = i - 5
            phase = "pre" if m < 0 else "post" if m >= walk else "walk"
            speed = 1.2 + 0.3 * math.sin(i / 3.0 + k) + rnd.uniform(-0.1, 0.1)
            made = {"gps_speed_ms": speed if phase == "walk" else None, "emp_hr_clean": 95 + way * 25 * (speed - 1.2) + rnd.uniform(-4, 4),
                    "emp_eda_scl_us": rnd.uniform(0.2, 3), "emp_skin_temp_c": 30 + rnd.uniform(-0.8, 0.8) + i / 30,
                    "emp_steps": 60 + 40 * speed + rnd.uniform(-9, 9), "atmo_temp_c": 8 + i * 0.08 + rnd.uniform(-0.3, 0.3),
                    "atmo_rh_pct": 62 - i * 0.25 + rnd.uniform(-1, 1), "atmo_pm25": rnd.uniform(3, 18), "atmo_co2_ppm": 420 + rnd.uniform(0, 80),
                    "ref_tl_c": 6 + (i // 10) * 0.4 + k * 0.1, "neon_pupil_left_mm": 3 + rnd.uniform(-0.4, 0.4) if i % 9 else None,
                    "neon_n_blinks": rnd.randint(4, 25), "neon_n_fixations": rnd.randint(60, 180)}
            values = {name: made.get(name, round(rnd.uniform(0, 100), 2)) for name in names}
            if "neon_n_saccades" in values:
                values["neon_n_saccades"] = rnd.randint(20, 90)
            if k == people - 1 and i > 12:
                values["gps_speed_ms"] = None
            rows.append(row(pid, start + 60 * m, phase, atmo_warmup=1 if i < 8 else 0, **values))
    return table_of(rows)


def made_up_info(root: Path) -> StudyInfo:
    (root / "data").mkdir(parents=True)
    return StudyInfo(str(root), str(root / "data"), StudySettings())


# ------------------------------------------------------------------------------------------------------------------------------ without Qt
class SourceRules(unittest.TestCase):
    FILES = ("gazewake_qt/study_charts.py", "gazewake_qt/study_compare.py", "tests/test_study_compare.py")

    def test_the_files_are_ascii_with_lf_line_ends_and_small(self):
        for rel in self.FILES:
            raw = (ROOT / rel).read_bytes()
            self.assertNotIn(b"\r", raw, rel)
            raw.decode("ascii")
            self.assertLess(len(raw), 200_000, rel)

    def imports(self, rel: str, top_only: bool):
        tree = ast.parse((ROOT / rel).read_bytes())
        found = []
        for node in tree.body if top_only else ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                found += [(node.level, (node.module or "").split(".")[0], a.name) for a in node.names]
            elif isinstance(node, ast.Import):
                found += [(0, a.name.split(".")[0], a.name) for a in node.names]
        return found

    def test_the_pictures_use_no_plotting_library_only_pyside_and_the_standard_library(self):
        for rel in self.FILES[:2]:
            for level, module, name in self.imports(rel, False):
                self.assertTrue(level or module in sys.stdlib_module_names or module in ("PySide6", "gazewake"), f"{rel}: {module} {name}")

    def test_the_window_imports_neither_the_study_window_nor_the_readers_when_it_is_loaded(self):
        names = {part for _level, module, name in self.imports("gazewake_qt/study_compare.py", True) for part in (module, name)}
        self.assertFalse(names & {"study_window", "study_db", "study_scan", "study_export", "study_readers", "window"}, names)


if HAVE_QT:
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRect, QRectF, Qt
    from PySide6.QtGui import QFontMetrics, QGuiApplication, QHelpEvent, QKeyEvent, QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QComboBox, QLabel, QPushButton, QRadioButton, QToolTip, QWidget)

    from gazewake_qt import appearance, study_export, study_exportui, theme
    from gazewake_qt import study_charts as charts
    from gazewake_qt import study_compare as sc

    def app() -> QApplication:
        appearance.prepare_offscreen()
        return appearance.make_app(["test"])

    def pump() -> None:
        QCoreApplication.processEvents()

    _TICK = threading.Event()                                        # never set: waiting for it lets the worker thread run

    def idle(milliseconds: int) -> None:
        until = time.monotonic() + milliseconds / 1000.0
        pump()
        while time.monotonic() < until:
            _TICK.wait(0.002)
            pump()

    def click(widget: QWidget, point: QPointF) -> None:
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point.toPoint())
        pump()

    def hover(widget: QWidget, point: QPointF) -> None:
        at = QPointF(point.toPoint())
        QCoreApplication.sendEvent(widget, QMouseEvent(QEvent.Type.MouseMove, at, widget.mapToGlobal(at), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                                                       Qt.KeyboardModifier.NoModifier))
        pump()

    def tool_tip_at(widget: QWidget, point: QPointF) -> str:
        QToolTip.showText(QPoint(0, 0), "")
        at = point.toPoint()
        QCoreApplication.sendEvent(widget, QHelpEvent(QEvent.Type.ToolTip, at, widget.mapToGlobal(at)))
        pump()
        return QToolTip.text()

    def press(widget: QWidget, *keys) -> None:
        for key in keys:
            QTest.keyClick(widget, key)
        pump()

    class Heard:
        """What a signal carried."""

        def __init__(self, signal):
            self.got: list = []
            signal.connect(self.take)

        def take(self, *args):
            self.got.append(args)

    class QtCase(unittest.TestCase):
        @classmethod
        def setUpClass(cls):
            cls.app = app()
            cls.themes = appearance.ThemeManager(cls.app, "light")

        def setUp(self):
            self.keep: list = []
            self.themes.set_choice("light")

        def tearDown(self):
            for widget in self.keep:
                widget.close()
                widget.deleteLater()
            QToolTip.hideText()
            pump()

        def window(self, table=None, size=(1280, 760), **kw) -> "sc.CompareWindow":
            kw.setdefault("background", False)
            w = sc.CompareWindow(plain_table() if table is None else table, self.themes, **kw)
            self.keep.append(w)
            w.resize(*size)
            w.show()
            pump()
            return w

        def on_tab(self, w, tab: int) -> None:
            w.show_tab(tab)
            pump()
            pump()

        def chosen(self, w, a: str, b: str, tab: int = 1) -> None:
            w.set_pair(a, b)
            self.on_tab(w, tab)

    # -------------------------------------------------------------------------------------------------------------------------- words, numbers, colours
    class WordsAndNumbers(QtCase):
        def test_a_rank_correlation_is_written_with_a_sign_and_never_as_minus_zero(self):
            got = [charts.rho_text(x) for x in (0.414, -1.0, 0.999, -0.001, 0.004, -0.006, 0.0, None)]
            self.assertEqual(got, ["+0.41", "-1.00", "+1.00", "0.00", "0.00", "-0.01", "0.00", "\u2013"])

        def test_values_and_words(self):
            got = [charts.number_text(x) for x in (None, 0, 9, 10, 104.0, 1013.25, 1.2345, 0.000123456, -0.0, float("nan"), 3.5e12)]
            self.assertEqual(got, ["no value", "0", "9", "10", "104", "1013.2", "1.23", "0.000123", "0", "no value", "3.5e+12"])
            self.assertEqual(charts.value_text(charts.Variable("x", "Speed", "m/s"), 1.5), "1.5 m/s")
            self.assertEqual(charts.value_text(charts.Variable("x", "Blinks"), 4), "4")
            self.assertEqual([charts.lag_words(x) for x in (0, 1, 5, -1, -30)],
                             ["", "1 minute later", "5 minutes later", "1 minute earlier", "30 minutes earlier"])
            self.assertEqual((charts.no_number_words(9), charts.no_number_words(10)), ("too few minutes", "a value never changed"))
            self.assertEqual(charts.Panel("P02", [], 0.41, 31).header, "P02 - rank correlation +0.41 (31 min)")
            self.assertEqual(charts.Panel("P02", [], None, 7).header, "P02 - too few minutes (7 min)")
            self.assertEqual(charts.Panel("P02", [], None, 31).header, "P02 - a value never changed (31 min)")

        def test_ticks_are_round_inside_the_range_and_a_range_is_never_empty(self):
            self.assertEqual([label for _, label in charts.nice_ticks(0.8, 1.6, 4)], ["0.8", "1.0", "1.2", "1.4", "1.6"])
            self.assertEqual([label for _, label in charts.nice_ticks(-3, 97, 5)], ["0", "20", "40", "60", "80"])
            for lo, hi in ((0.0, 1e-7), (-5000.0, 123456.0), (1013.1, 1013.3), (-1.0, -0.5)):
                ticks = charts.nice_ticks(lo, hi, 5)
                self.assertTrue(2 <= len(ticks) <= 12, (lo, hi, ticks))
                self.assertTrue(all(lo - 1e-9 <= v <= hi + 1e-9 for v, _ in ticks))
                self.assertEqual(len({label for _, label in ticks}), len(ticks), ticks)
            for values in ([], [5.0], [0.0, 0.0], [-2.0, -2.0], [1.0, 3.0]):
                lo, hi = charts.value_range(values)
                self.assertTrue(lo < hi and all(lo <= v <= hi for v in values), (values, lo, hi))

        def test_long_names_are_wrapped_into_the_lines_they_are_given(self):
            fm = QFontMetrics(self.app.font())
            name = "Average saccade peak speed of the quick eye movements"
            lines = charts.wrap_lines(fm, name, 200, 2)
            self.assertEqual(len(lines), 2)
            self.assertTrue(all(fm.horizontalAdvance(line) <= 200 for line in lines), lines)
            self.assertEqual(charts.wrap_lines(fm, "Steps", 200, 2), ["Steps"])
            short = charts.wrap_lines(fm, name, 60, 2)
            self.assertEqual(len(short), 2)
            self.assertTrue(short[-1].endswith("\u2026"), short)

        def test_the_cell_colours_are_the_poles_and_black_or_white_is_always_readable_on_them(self):
            for tokens, low, middle, high in ((theme.LIGHT, "#257de0", "#efefef", "#ec4647"), (theme.DARK, "#338ced", "#383838", "#eb6263")):
                self.assertEqual([charts.cell_fill(x, tokens) for x in (-1.0, 0.0, 1.0)], [low, middle, high])
                for i in range(-100, 101):
                    fill = charts.cell_fill(i / 100, tokens)
                    ink = charts.ink_on(fill)
                    self.assertIn(ink, ("#000000", "#ffffff"))
                    self.assertGreaterEqual(theme.contrast_ratio(ink, fill), 4.5, (tokens.name, i, fill))

        def test_the_summary_line_for_each_case(self):
            table, everyone = plain_table(), study_stats.Selection(None)

            def texts(a, b, people=None, lag=0):
                chosen = everyone if people is None else study_stats.Selection(frozenset(people))
                return sc.summary_texts(study_stats.pair_summary(table, a, b, chosen, lag))
            self.assertEqual(texts(SPEED, HEART), ("Median over 3 people: +1.00; 2 of 3 in the same direction", "Not counted: P04 (too few minutes)."))
            self.assertEqual(texts(SPEED, STEPS), ("Median over 2 people: 0.00; no common direction",
                                                   "Not counted: P03 (a value never changed), P04 (too few minutes)."))
            self.assertEqual(texts(SPEED, HEART, ["P02"]), ("Only 1 person can be counted: -1.00", ""))
            self.assertEqual(texts(SPEED, HEART, ["P04"]),
                             ("Too few minutes: a number needs at least 10 minutes with both values for one person.", ""))
            self.assertEqual(texts(SPEED, STEPS, ["P03"]), ("No number: one of the two values never changed in these minutes.", ""))
            self.assertEqual(texts(SPEED, STEPS, ["P03", "P04"]), ("No number: one of the two values never changed in these minutes.",
                                                                   "Not counted: P03 (a value never changed), P04 (too few minutes)."))
            self.assertEqual(texts(SPEED, "atmo_rh_pct")[0], "No minute has both values.")
            many = study_stats.PairSummary({f"P{i:02d}": (None, 3) for i in range(1, 9)} | {"P09": (0.5, 20), "P10": (0.5, 20)}, 0.5, 2, 2, 40)
            self.assertEqual(sc.summary_texts(many), ("Median over 2 people: +0.50; 2 of 2 in the same direction",
                                                      "Not counted: 8 of 10 people (too few minutes: 8)."))

        def test_the_names_are_those_of_the_viewer_with_the_units_in_the_order_of_the_devices(self):
            table = plain_table()
            found = sc.screen_variables(table)
            self.assertEqual([v.column for v in found], [HEART, STEPS, SPEED, AIR])
            wanted = urbanheat.make_labels([c.name for c in study_stats.variables(table)], {c.name: c.description for c in table.columns})
            self.assertEqual({v.column: v.label for v in found}, wanted)
            self.assertEqual(found[0].title, "Heart rate after screening (bpm)")
            named = sc.screen_variables(table, {HEART: ("Pulse as the old database calls it", "1/min"), SPEED: ("Pace", ""), "gps_n_fix": ("x", "")})
            by = {v.column: v for v in named}
            self.assertEqual(by[HEART].title, "Pulse as the old database calls it (1/min)")
            self.assertEqual(by[SPEED].title, "Pace (m/s)", "a missing unit comes from the table")
            self.assertEqual(by[STEPS].label, wanted[STEPS])
            self.assertNotIn("gps_n_fix", by)
            twice = sc.screen_variables(table, {HEART: ("Temperature", "bpm"), AIR: ("temperature", "degC")})
            self.assertEqual([v.label for v in twice if v.column in (HEART, AIR)], ["Temperature (Wristband)", "temperature (Air sensor)"])
            same = sc.screen_variables(table, {HEART: ("Value", ""), STEPS: ("Value", "")})
            self.assertEqual([v.label for v in same[:2]], [f"Value (Wristband) ({HEART})", f"Value (Wristband) ({STEPS})"])

    # -------------------------------------------------------------------------------------------------------------------------- the overview
    class Overview(QtCase):
        def test_the_square_shows_the_usual_values_and_the_median_of_the_people(self):
            w = self.window()
            self.assertEqual(w.tabs.currentIndex(), sc.OVERVIEW)
            self.assertEqual([w.tabs.tabText(i) for i in range(w.tabs.count())], ["Overview", "Two values", "Over time", "Table"])
            self.assertEqual(w.overview_values(), [HEART, STEPS, SPEED, AIR])
            self.assertIs(w.matrix_stack.currentWidget(), w.matrix)
            canvas = w.matrix.canvas
            self.assertEqual(canvas.cell_text(SPEED, HEART), "+1.00")
            self.assertEqual(canvas.cell_text(HEART, SPEED), "+1.00")
            self.assertEqual(canvas.cell_text(SPEED, STEPS), "0.00")
            self.assertEqual(canvas.cell_text(SPEED, SPEED), "", "the diagonal is empty")
            self.assertEqual(canvas.tip_lines((SPEED, HEART))[:3],
                             ["Row: Walking speed (m/s)", "Column: Heart rate after screening (bpm)",
                              "+1.00: median of 3 people, 2 of 3 in the same direction, 36 minutes"])
            self.assertIn("0.00: median of 2 people, no common direction, 24 minutes", canvas.tip_lines((SPEED, STEPS)))
            self.assertFalse(w.pair_bar.isVisible(), "the two choosers belong to the other tabs")
            self.assertIn("the value of its column.", w.how_label.text())

        def test_without_a_number_a_cell_holds_a_dash_and_says_why(self):
            w = self.window()
            w.lag_box.setValue(3)
            canvas = w.matrix.canvas
            self.assertEqual(canvas.cell_text(SPEED, HEART), "\u2013")
            self.assertIn("No number: too few minutes.", canvas.tip_lines((SPEED, HEART)))
            self.assertIn("Column: Heart rate after screening (bpm), 3 minutes later", canvas.tip_lines((SPEED, HEART)))
            self.assertIn("the value of its column, taken 3 minutes later.", w.how_label.text())
            w.lag_box.setValue(0)
            w.set_participants(["P03"])
            self.assertEqual(canvas.cell_text(SPEED, STEPS), "\u2013")
            self.assertIn("No number: a value never changed.", canvas.tip_lines((SPEED, STEPS)))

        def test_a_click_on_a_cell_opens_the_pair_and_both_screens_give_the_same_number(self):
            w = self.window(lively_table())
            w.lag_box.setValue(2)
            canvas = w.matrix.canvas
            heard = Heard(w.matrix.cellClicked)
            expected = study_stats.pair_summary(w.table, STEPS, AIR, w.selection(), 2)
            self.assertEqual(canvas.cell_text(STEPS, AIR), charts.rho_text(expected.median))
            click(canvas, canvas.cell_rect(STEPS, AIR).center())
            self.assertEqual(heard.got, [(STEPS, AIR)])
            self.assertEqual((w.tabs.currentIndex(), w.pair()), (sc.TWO_VALUES, (STEPS, AIR)), "the row is the first value, the column the second")
            self.assertIn(f": {charts.rho_text(expected.median)};", w.summary_label.text())
            self.assertTrue(w.pair_bar.isVisible())
            self.assertEqual((w.a_box.currentData(), w.b_box.currentData()), (STEPS, AIR))

        def test_the_diagonal_and_the_names_do_nothing_and_a_dash_can_be_looked_at(self):
            w = self.window()
            canvas = w.matrix.canvas
            heard = Heard(w.matrix.cellClicked)
            click(canvas, canvas.cell_rect(SPEED, SPEED).center())
            click(canvas, canvas.row_label_rect(0).center())
            click(canvas, canvas.legend_rect().center())
            self.assertEqual(heard.got, [])
            w.lag_box.setValue(3)
            click(canvas, canvas.cell_rect(SPEED, HEART).center())
            self.assertEqual(heard.got, [(SPEED, HEART)])
            self.assertTrue(w.summary_label.text().startswith("Too few minutes"))

        def test_the_mouse_shows_a_cell_or_the_whole_name(self):
            w = self.window()
            canvas = w.matrix.canvas
            self.assertIn("+1.00: median of 3 people, 2 of 3 in the same direction, 36 minutes",
                          tool_tip_at(canvas, canvas.cell_rect(SPEED, HEART).center()))
            text = tool_tip_at(canvas, canvas.row_label_rect(0).center())
            self.assertIn("Heart rate after screening (bpm)", text)
            self.assertIn("left empty just after the band was put on", text, "the whole description")
            hover(canvas, canvas.cell_rect(HEART, AIR).center())
            self.assertEqual(canvas.hover, (HEART, AIR))
            self.assertEqual(canvas.cursor().shape(), Qt.CursorShape.PointingHandCursor)
            hover(canvas, canvas.cell_rect(HEART, HEART).center())
            self.assertIsNone(canvas.hover)

        def test_the_keys_move_over_the_cells_past_the_diagonal_and_enter_opens_one(self):
            w = self.window()
            canvas = w.matrix.canvas
            heard = Heard(w.matrix.cellClicked)
            canvas.setFocus(Qt.FocusReason.TabFocusReason)
            pump()
            self.assertEqual(canvas.marker, (HEART, STEPS))
            press(canvas, Qt.Key.Key_Right)
            self.assertEqual(canvas.marker, (HEART, SPEED))
            press(canvas, Qt.Key.Key_Left, Qt.Key.Key_Left)
            self.assertEqual(canvas.marker, (HEART, STEPS), "there is nothing left of it but the diagonal")
            press(canvas, Qt.Key.Key_Down)
            self.assertEqual(canvas.marker, (SPEED, STEPS), "the diagonal is stepped over")
            press(canvas, Qt.Key.Key_End)
            self.assertEqual(canvas.marker, (SPEED, AIR))
            press(canvas, Qt.Key.Key_PageDown)
            self.assertEqual(canvas.marker, (SPEED, AIR), "the last row of the last column is the diagonal")
            press(canvas, Qt.Key.Key_Home, Qt.Key.Key_PageUp)
            self.assertEqual(canvas.marker, (STEPS, HEART), "the first row of the first column is the diagonal")
            marker = canvas.marker
            self.assertIn(canvas.tip_lines(marker)[0], canvas.accessibleDescription())
            press(canvas, Qt.Key.Key_Return)
            self.assertEqual(heard.got, [marker])
            self.assertEqual(w.pair(), marker)

        def check_places(self, w, count: int) -> None:
            canvas = w.matrix.canvas
            inside = QRectF(0, 0, canvas.width(), canvas.height())
            boxes = canvas.label_boxes()
            self.assertEqual(len(boxes), 2 * count)
            cells = [canvas.cell_rect(a, b) for a in w.overview_values() for b in w.overview_values()]
            for i, (kind, column, box, lines) in enumerate(boxes):
                self.assertTrue(inside.contains(box), (kind, column, box, inside))
                index = w.overview_values().index(column)
                room = canvas.row_label_rect(index) if kind == "row" else canvas.column_label_rect(index)
                self.assertTrue(room.adjusted(-0.5, -0.5, 0.5, 0.5).contains(box), (kind, column, box, room))
                self.assertTrue(1 <= len(lines) <= 2)
                self.assertNotIn("\u2026", "".join(lines), "no name is cut")
                for other in boxes[i + 1:]:
                    self.assertFalse(box.intersects(other[2]), (column, other[1]))
                self.assertFalse(any(box.intersects(cell) for cell in cells), (kind, column))
                self.assertFalse(box.intersects(canvas.legend_rect()), (kind, column))
            width = QFontMetrics(canvas._fonts()[2]).horizontalAdvance("-0.00")
            for i, cell in enumerate(cells):
                self.assertTrue(inside.contains(cell) and cell.width() >= width + 4 and cell.height() >= 18, cell)
                self.assertFalse(any(cell.adjusted(0.1, 0.1, -0.1, -0.1).intersects(o) for o in cells[i + 1:]))
            self.assertGreaterEqual(canvas.legend_rect().height(), 90)

        def test_no_names_or_cells_overlap_with_the_usual_and_with_twenty_values_at_every_size(self):
            table = lively_table(3, names=MANY)
            for size in ((890, 560), (1366, 768), (1920, 1080)):
                w = self.window(table, size=size)
                self.assertEqual((w.width(), w.height()), size)
                self.assertEqual(len(w.overview_values()), 13)
                self.check_places(w, 13)
                self.assertLessEqual(w.matrix.canvas.width(), w.matrix.area.viewport().width(), "the usual values fit across")
                w.set_overview_values(list(MANY)[:20])
                pump()
                self.assertEqual(len(w.overview_values()), 20)
                self.check_places(w, 20)
                bars = w.matrix.area.horizontalScrollBar(), w.matrix.area.verticalScrollBar()
                if size == (890, 560):
                    self.assertTrue(bars[0].maximum() > 0 and bars[1].maximum() > 0, "twenty values scroll in the smallest window")
                    canvas = w.matrix.canvas
                    canvas.setFocus()
                    press(canvas, Qt.Key.Key_PageDown, Qt.Key.Key_End)
                    seen = canvas.visibleRegion().boundingRect()
                    self.assertTrue(seen.contains(canvas.cell_rect(*canvas.marker).center().toPoint()), "the marked cell is scrolled into view")
                if size == (1920, 1080):
                    self.assertEqual((bars[0].maximum(), bars[1].maximum()), (0, 0))

        def test_the_names_stay_at_the_edges_while_a_large_square_is_scrolled(self):
            w = self.window(lively_table(3, names=MANY), size=(890, 560))
            w.set_overview_values(MANY[:20])
            pump()
            canvas, area = w.matrix.canvas, w.matrix.area
            across, down = area.horizontalScrollBar(), area.verticalScrollBar()
            self.assertTrue(across.maximum() > 0 and down.maximum() > 0)
            heard = Heard(w.matrix.cellClicked)
            for x, y in ((0, 0), (across.maximum() // 2, down.maximum() // 2), (across.maximum(), down.maximum())):
                across.setValue(x)
                down.setValue(y)
                pump()
                seen = QRectF(canvas.visibleRegion().boundingRect())
                self.assertEqual((seen.left(), seen.top()), (x, y))
                corner = canvas.legend_rect()
                self.assertEqual((corner.left(), corner.top()), (x, y), "the colour key stays in the corner")
                shown = {"row": 0, "column": 0}
                for kind, column, box, _lines in canvas.label_boxes():
                    if kind == "row":
                        self.assertTrue(x <= box.left() and box.right() <= x + canvas.label_w, (column, box, x))
                        shown[kind] += seen.contains(box) and box.top() >= corner.bottom()
                    else:
                        self.assertTrue(y <= box.top() and box.bottom() <= y + canvas.header_h, (column, box, y))
                        shown[kind] += seen.contains(box) and box.left() >= corner.right()
                self.assertGreaterEqual(min(shown.values()), 4, (x, y, shown))
                # the picture itself shows the names where they are said to be
                image = w.matrix.grab().toImage()
                band = [image.pixelColor(px, int(canvas.header_h) + py).name() for px in range(4, int(canvas.label_w) - 4, 2) for py in range(4, 40)]
                self.assertGreater(len(set(band)), 3, "words are painted in the band of the row names")
                self.assertNotIn(charts.cell_fill(1.0, theme.current()), band, "no cell shows through it")
            # no cut number stands beside a name: a cell that is partly under the names shows its colour only
            across.setValue(int(canvas.cell_w * 1.6))
            down.setValue(int(canvas.cell_rect(w.overview_values()[0], w.overview_values()[1]).height() * 1.6))
            pump()
            edge = canvas.legend_rect()
            fm = QFontMetrics(canvas._fonts()[2])
            cut = whole = 0
            for a in w.overview_values():
                for b in w.overview_values():
                    box, text = canvas.cell_rect(a, b), canvas.cell_text(a, b)
                    if not text:
                        continue
                    left = box.center().x() - fm.horizontalAdvance(text) / 2.0
                    top = box.center().y() - fm.height() / 2.0
                    expected = (left < edge.right() and box.right() > edge.right()) or (top < edge.bottom() and box.bottom() > edge.bottom())
                    if box.right() > edge.right() and box.bottom() > edge.bottom():       # partly seen
                        self.assertEqual(canvas.number_is_cut(a, b), expected, (a, b, box, edge))
                        cut += expected
                        whole += not expected
            self.assertTrue(cut and whole, (cut, whole))
            # under the names nothing can be picked; what is beside them can
            under = QPointF(across.value() + canvas.label_w / 2.0, down.value() + canvas.header_h + 30.0)
            self.assertIsNone(canvas.hit(under.x(), under.y()))
            click(canvas, under)
            self.assertEqual(heard.got, [])
            self.assertIn("(", tool_tip_at(canvas, under), "the whole name of the row that is read there")
            self.assertIsNone(canvas.hit(across.value() + canvas.label_w + 30.0, down.value() + canvas.header_h / 2.0))
            # the keys scroll the marked cell out from under the names
            canvas.setFocus()
            columns = w.overview_values()
            for keys, wanted in (((Qt.Key.Key_PageUp, Qt.Key.Key_Home), (columns[0], columns[1])),
                                 ((Qt.Key.Key_PageDown, Qt.Key.Key_End), (columns[-1], columns[-2])),
                                 ((Qt.Key.Key_PageUp, Qt.Key.Key_Home), (columns[0], columns[1]))):
                press(canvas, *keys)
                self.assertEqual(canvas.marker, wanted)
                box = canvas.cell_rect(*canvas.marker)
                seen = QRectF(canvas.visibleRegion().boundingRect())
                free = seen.adjusted(canvas.label_w, canvas.header_h, 0, 0)
                self.assertTrue(free.adjusted(-1, -1, 1, 1).contains(box), (wanted, box, free))
            click(canvas, canvas.cell_rect(columns[0], columns[1]).center())
            self.assertEqual(heard.got, [(columns[0], columns[1])])

        def test_a_middle_number_that_reads_as_nought_points_neither_way(self):
            near = study_stats.PairSummary({"P01": (0.004, 20), "P02": (0.006, 20), "P03": (-0.5, 20)}, 0.004, 3, 2, 60)
            self.assertEqual(sc.summary_texts(near)[0], "Median over 3 people: 0.00; no common direction")
            w = self.window()
            w.matrix.canvas.summaries = {(SPEED, HEART): near}
            self.assertIn("0.00: median of 3 people, no common direction, 60 minutes", w.matrix.canvas.tip_lines((SPEED, HEART)))
            just = study_stats.PairSummary({"P01": (0.006, 20), "P02": (0.007, 20)}, 0.0065, 2, 2, 40)
            self.assertEqual(sc.summary_texts(just)[0], "Median over 2 people: +0.01; 2 of 2 in the same direction")

        def test_the_list_beside_it_ticks_two_to_twenty_values(self):
            w = self.window(lively_table(3, names=MANY))
            items = w.value_items()
            self.assertEqual(sorted(items), sorted(MANY))
            self.assertEqual([w.chooser.topLevelItem(i).text(0) for i in range(w.chooser.topLevelItemCount())],
                             ["Wristband", "Phone GPS", "Air sensor", "Weather station", "Eye tracker"])
            ticked = [c for c, item in items.items() if item.checkState(0) == Qt.CheckState.Checked]
            self.assertEqual(sorted(ticked), sorted(study_stats.DEFAULT_OVERVIEW))
            w.none_btn.click()
            self.assertEqual(w.overview_values(), [])
            self.assertEqual((w.matrix_stack.currentWidget(), w.matrix_sentence.text()), (w.matrix_sentence, sc.TOO_FEW_VALUES))
            items[SPEED].setCheckState(0, Qt.CheckState.Checked)
            self.assertEqual(w.matrix_sentence.text(), sc.TOO_FEW_VALUES)
            items[HEART].setCheckState(0, Qt.CheckState.Checked)
            self.assertIs(w.matrix_stack.currentWidget(), w.matrix)
            self.assertEqual([v.column for v in w.matrix.canvas.variables], [HEART, SPEED], "in the order of the list")
            for column in [c for c in items if c not in (SPEED, HEART)][:18]:
                items[column].setCheckState(0, Qt.CheckState.Checked)
            self.assertEqual(len(w.overview_values()), 20)
            extra = next(c for c in items if c not in w.overview_values())
            items[extra].setCheckState(0, Qt.CheckState.Checked)
            self.assertEqual(items[extra].checkState(0), Qt.CheckState.Unchecked, "a twenty-first is refused")
            self.assertEqual(len(w.overview_values()), 20)
            self.assertIn("At most 20 values", w.count_label.text())
            w.usual_btn.click()
            self.assertEqual(sorted(w.overview_values()), sorted(study_stats.DEFAULT_OVERVIEW))
            self.assertIn("Ticked: 13", w.count_label.text())
            item = w.value_items()[SPEED]
            w.chooser.setCurrentItem(item)
            press(w.chooser, Qt.Key.Key_Space)
            self.assertNotIn(SPEED, w.overview_values(), "Space ticks and unticks")

        def test_the_cells_are_painted_in_their_colours_in_both_themes(self):
            w = self.window()
            for name in ("light", "dark", "light"):
                self.themes.set_choice(name)
                pump()
                canvas = w.matrix.canvas
                image = canvas.grab().toImage()
                for pair, rho in (((SPEED, HEART), 1.0), ((SPEED, STEPS), 0.0), ((HEART, STEPS), None)):
                    box = canvas.cell_rect(*pair)
                    got = image.pixelColor(int(box.left()) + 4, int(box.center().y())).name()
                    if rho is not None:
                        self.assertEqual(got, charts.cell_fill(rho, theme.current()), (name, pair))

    # -------------------------------------------------------------------------------------------------------------------------- two values
    class TwoValues(QtCase):
        def test_the_title_of_the_axis_across_stands_under_the_last_pictures(self):
            w = self.window(lively_table(3), size=(1400, 900))
            self.on_tab(w, sc.TWO_VALUES)
            grid = w.grid
            below = grid.area.y() + grid.canvas.panel_rect(2).bottom()
            self.assertLess(below, grid.height() - 100, "three pictures leave room under them")
            self.assertTrue(below <= grid.across_box().top() <= below + 6, (below, grid.across_box()))

            def read() -> int:
                """How many colours the picture of the whole grid has where the title is written (the words must not lie under the pictures)."""
                image = grid.grab().toImage()
                box = grid.across_box().toRect()
                return len({image.pixelColor(x, y).name() for x in range(box.center().x() - 60, box.center().x() + 60) for y in range(box.top(), box.bottom())})
            self.assertFalse(grid.area.geometry().intersects(grid.across_box().toRect()), (grid.area.geometry(), grid.across_box()))
            self.assertGreater(read(), 3)
            self.assertEqual(grid.more_words(), "")
            self.assertEqual(grid.area.verticalScrollBar().maximum(), 0)
            w.set_table(lively_table(20))
            w.resize(890, 560)
            pump()
            self.assertEqual(grid.across_box().bottom(), grid.height() - 2, "below the pictures that scroll")
            self.assertGreaterEqual(grid.across_box().top(), grid.area.geometry().bottom())
            self.assertGreater(read(), 3)
            self.assertNotEqual(grid.more_words(), "")
            self.assertGreater(grid.area.verticalScrollBar().maximum(), 0)
            w.set_table(lively_table(3))
            w.resize(1400, 900)
            pump()
            self.assertEqual((grid.more_words(), grid.area.verticalScrollBar().maximum()), ("", 0), "and back again")
            self.assertGreater(read(), 3)

        def test_each_participant_has_a_picture_with_the_same_axes_and_the_summary_above(self):
            w = self.window()
            self.on_tab(w, sc.TWO_VALUES)
            self.assertEqual(w.pair(), (SPEED, HEART), "speed and heart rate are looked at first")
            self.assertIs(w.two_stack.currentWidget(), w.grid)
            canvas = w.grid.canvas
            self.assertEqual([p.header for p in canvas.panels], ["P01 - rank correlation +1.00 (12 min)", "P02 - rank correlation -1.00 (12 min)",
                                                                 "P03 - rank correlation +1.00 (12 min)", "P04 - too few minutes (8 min)"])
            self.assertEqual([len(p.points) for p in canvas.panels], [p.n for p in canvas.panels])
            self.assertEqual(w.summary_label.text(), "Median over 3 people: +1.00; 2 of 3 in the same direction")
            self.assertEqual(w.note_label.text(), "Not counted: P04 (too few minutes).")
            self.assertEqual(w.grid.titles(), ("\u2191 Heart rate after screening (bpm)", "Walking speed (m/s) \u2192"))
            self.assertEqual(canvas.x_range, charts.value_range([1.0, 1.11]))
            self.assertEqual(canvas.y_range, charts.value_range([89.0, 111.0]), "one range for everyone")
            self.assertFalse(w.highlight_box.isVisible())
            self.assertAlmostEqual(canvas.point_pos("P01", start_of(0)).x() - canvas.panel_rect(0).x(),
                                   canvas.point_pos("P02", start_of(1)).x() - canvas.panel_rect(1).x(), places=6)

        def test_the_pictures_never_overlap_and_the_rows_that_are_seen_are_whole(self):
            table = lively_table(20)
            for size in ((890, 560), (1366, 768), (1920, 1080)):
                w = self.window(table, size=size)
                self.on_tab(w, sc.TWO_VALUES)
                canvas = w.grid.canvas
                rects = [canvas.panel_rect(i) for i in range(20)]
                fm = QFontMetrics(charts._font(canvas.font(), theme.FONT_PX["small"], True))
                longest = fm.horizontalAdvance("P20 - a value never changed (1440 min)")
                for i, box in enumerate(rects):
                    self.assertTrue(QRectF(0, 0, canvas.width() + 0.5, canvas.height() + 0.5).contains(box), (size, i, box))
                    self.assertLessEqual(longest, box.width() - canvas.SIDE, size)
                    self.assertTrue(box.contains(canvas.plot_rect(i)) and canvas.plot_rect(i).width() > 150 and canvas.plot_rect(i).height() > 100)
                    self.assertFalse(any(box.adjusted(0.1, 0.1, -0.1, -0.1).intersects(o) for o in rects[i + 1:]))
                self.assertEqual(w.grid.area.horizontalScrollBar().maximum(), 0)
                seen = w.grid.area.viewport().height()
                hidden = canvas.height() > seen
                if hidden:
                    rows_seen = seen / canvas.panel_h
                    self.assertLess(abs(rows_seen - round(rows_seen)), 0.05, (size, seen, canvas.panel_h))
                self.assertEqual(w.grid.more_words(), "Scroll down for more participants." if hidden else "")
                self.assertEqual(hidden, size != (1920, 1080), (size, canvas.height(), seen))
                self.assertEqual(w.note_label.text(), "Not counted: P20 (too few minutes).")

        def test_a_few_pictures_use_the_room_of_a_large_window(self):
            w = self.window(size=(1920, 1080))
            self.on_tab(w, sc.TWO_VALUES)
            canvas = w.grid.canvas
            self.assertEqual(canvas.columns, 2, "four participants as two by two")
            self.assertGreater(canvas.panel_h, 380)
            self.assertLessEqual(canvas.height(), w.grid.area.viewport().height())
            w.set_participants(["P02"])
            self.assertEqual(canvas.columns, 1)
            self.assertGreater(canvas.panel_h, 700)
            w.resize(890, 560)
            pump()
            w.everyone_action.trigger()
            self.assertEqual(canvas.columns, 3)
            self.assertEqual(w.grid.more_words(), "Scroll down for more participants.")

        def test_a_click_on_a_dot_offers_that_moment_and_the_button_asks_for_it(self):
            w = self.window()
            self.on_tab(w, sc.TWO_VALUES)
            asked, picked = Heard(w.moment_requested), Heard(w.grid.pointClicked)
            canvas = w.grid.canvas
            self.assertFalse(w.moment_bar.isVisible())
            minute = start_of(0) + 5 * 60
            click(canvas, canvas.point_pos("P01", minute) + QPointF(3, 2))
            self.assertEqual(picked.got, [("P01", minute)])
            self.assertTrue(w.moment_bar.isVisible())
            self.assertEqual(w.moment_label.text(), "P01 at 09:05 on 4 Mar 2031")
            self.assertEqual(w.moment_btn.text(), "Show this moment in the video")
            self.assertEqual(asked.got, [], "nothing happens until the button is pressed")
            w.moment_btn.click()
            self.assertEqual(asked.got, [("P01", minute)])
            self.assertIsInstance(asked.got[0][1], int)
            w.moment_close.click()
            self.assertEqual((w.moment_bar.isVisible(), w.moment()), (False, None))
            click(canvas, canvas.plot_rect(0).topLeft() + QPointF(3, 3))
            self.assertEqual(len(picked.got), 1, "no dot within 12 pixels")
            other = start_of(1) + 11 * 60
            click(canvas, canvas.point_pos("P02", other))
            self.assertEqual(w.moment_label.text(), "P02 at 10:11 on 4 Mar 2031")
            press(canvas, Qt.Key.Key_Escape)
            self.assertFalse(w.moment_bar.isVisible(), "Escape closes the bar")

        def test_with_a_delay_the_titles_the_tool_tip_and_the_bar_say_which_time_is_which(self):
            w = self.window()
            self.on_tab(w, sc.TWO_VALUES)
            w.lag_box.setValue(2)
            self.assertEqual(w.note_label.text(), "The second value is taken 2 minutes later. Not counted: P04 (too few minutes).")
            self.assertEqual(w.grid.titles()[0], "\u2191 Heart rate after screening (bpm), 2 minutes later")
            canvas = w.grid.canvas
            self.assertEqual(canvas.panels[0].points[0], (start_of(0), 1.0, 102.0))
            self.assertEqual(canvas.panels[0].n, 10)
            self.assertEqual(tool_tip_at(canvas, canvas.point_pos("P01", start_of(0))).count("09:02"), 1)
            click(canvas, canvas.point_pos("P01", start_of(0)))
            self.assertEqual(w.moment_label.text(), "P01 at 09:00 on 4 Mar 2031 (the first value; the second is from 09:02)")
            self.assertEqual(w.moment(), ("P01", start_of(0)))
            w.lag_box.setValue(-1)
            self.assertFalse(w.moment_bar.isVisible(), "a change of the filters takes the bar away")
            self.assertIn("taken 1 minute earlier", w.note_label.text())
            w.lag_box.setValue(3)
            self.assertTrue(w.summary_label.text().startswith("Too few minutes"))
            self.assertEqual(w.grid.canvas.panels[0].header, "P01 - too few minutes (9 min)")
            self.assertEqual((w.lag_box.minimum(), w.lag_box.maximum()), (-30, 30))
            self.assertEqual(w.lag_box.suffix(), " minutes later")

        def test_the_delay_is_written_as_later_or_earlier_and_typed_as_before(self):
            w = self.window()
            box = w.lag_box
            for value, words in ((0, "0 minutes later"), (1, "1 minute later"), (5, "5 minutes later"), (-1, "1 minute earlier"),
                                 (-30, "30 minutes earlier"), (2, "2 minutes later")):
                box.setValue(value)
                self.assertEqual((box.text(), box.value(), w.lag_min()), (words, value, value))
            box.setValue(0)
            box.stepDown()
            self.assertEqual((box.value(), box.text()), (-1, "1 minute earlier"))
            box.stepDown()
            self.assertEqual((box.value(), box.text()), (-2, "2 minutes earlier"))
            box.stepUp()
            box.stepUp()
            self.assertEqual((box.value(), box.text()), (0, "0 minutes later"))

            def typed(start: int, text: str) -> tuple:
                box.setValue(start)
                box.setFocus()
                box.selectAll()                                          # the number, not the words behind it
                QTest.keyClicks(box, text)
                press(box, Qt.Key.Key_Return)
                return box.value(), box.text()
            self.assertEqual(typed(0, "-3"), (-3, "3 minutes earlier"), "a number below 0 takes an earlier minute")
            self.assertEqual(typed(-3, "7"), (-7, "7 minutes earlier"), "beside the word earlier a number means earlier")
            self.assertEqual(typed(-7, "-2"), (-2, "2 minutes earlier"))
            self.assertEqual(typed(-2, "+4"), (4, "4 minutes later"), "a plus sign means later")
            self.assertEqual(typed(4, "12"), (12, "12 minutes later"))
            self.assertEqual(typed(12, "0"), (0, "0 minutes later"))
            self.assertEqual(typed(5, "99")[0], 9, "no more than 30 can be typed")
            for start in (-5, 5):
                box.setValue(start)
                box.interpretText()
                self.assertEqual(box.value(), start, "reading the text again changes nothing")
            self.assertIn("later", box.toolTip())

        def test_the_tool_tip_and_the_keys_of_the_small_pictures(self):
            w = self.window()
            self.on_tab(w, sc.TWO_VALUES)
            canvas = w.grid.canvas
            text = tool_tip_at(canvas, canvas.point_pos("P02", start_of(1) + 11 * 60))
            for part in ("P02, 4 Mar 2031, 10:11", "Walking speed: 1.11 m/s", "Heart rate after screening: 89 bpm", "Click to show this moment."):
                self.assertIn(part, text)
            self.assertIn("P04 - too few minutes (8 min)", tool_tip_at(canvas, canvas.panel_rect(3).topLeft() + QPointF(20, 8)))
            heard = Heard(w.grid.pointClicked)
            canvas.setFocus(Qt.FocusReason.TabFocusReason)
            pump()
            self.assertEqual(canvas.marker, ("P01", start_of(0)))
            press(canvas, Qt.Key.Key_Right, Qt.Key.Key_Right)
            self.assertEqual(canvas.marker, ("P01", start_of(0) + 120))
            press(canvas, Qt.Key.Key_Down)
            self.assertEqual(canvas.marker, ("P02", start_of(1) + 120))
            press(canvas, Qt.Key.Key_End, Qt.Key.Key_Right)
            self.assertEqual(canvas.marker, ("P02", start_of(1) + 11 * 60))
            press(canvas, Qt.Key.Key_PageDown, Qt.Key.Key_Down, Qt.Key.Key_Down)
            self.assertEqual(canvas.marker[0], "P04")
            press(canvas, Qt.Key.Key_Home, Qt.Key.Key_Up, Qt.Key.Key_Space)
            self.assertEqual(heard.got, [("P03", start_of(2))])
            self.assertEqual(w.moment(), ("P03", start_of(2)))

        def test_all_together_shows_one_participant_on_top_and_no_number_of_the_whole_cloud(self):
            w = self.window()
            self.on_tab(w, sc.TWO_VALUES)
            w.together_btn.setChecked(True)
            pump()
            cloud = w.cloud
            self.assertIs(w.two_stack.currentWidget(), cloud)
            self.assertTrue(w.highlight_box.isVisible())
            self.assertEqual([w.highlight_box.itemText(i) for i in range(w.highlight_box.count())], ["nobody", "P01", "P02", "P03", "P04"])
            self.assertEqual(w.summary_label.text(), "Median over 3 people: +1.00; 2 of 3 in the same direction")
            self.assertIn(sc.TOGETHER_NOTE, w.note_label.text())
            self.assertEqual(sum(map(len, cloud.points.values())), 44)
            self.assertIsNone(cloud.highlighted())
            self.assertEqual(cloud.legend()[0][0], "quiet")
            words = [*cloud.titles(), *(text for _, text in cloud.legend()), cloud.accessibleDescription()]
            words += [line for pid, found in cloud.points.items() for minute, _x, _y in found for line in cloud.tip_lines((pid, minute))]
            self.assertFalse([t for t in words if re.search(r"[+-]\d\.\d\d|correlation|median", t, re.IGNORECASE)])
            w.highlight_box.setCurrentIndex(3)
            self.assertEqual((cloud.chosen, cloud.highlighted()), ("P03", "P03"))
            self.assertEqual(cloud.legend(), [("accent", "P03"), ("quiet", "everyone else")])
            far = start_of(1) + 11 * 60
            hover(cloud, cloud.point_pos("P02", far))
            self.assertEqual(cloud.highlighted(), "P02", "the one pointed at comes on top")
            QCoreApplication.sendEvent(cloud, QEvent(QEvent.Type.Leave))
            self.assertEqual(cloud.highlighted(), "P03")
            first = start_of(0) + 11 * 60                                       # P01 and P03 have the same values: the chosen one is on top
            self.assertEqual(cloud.hit(cloud.point_pos("P01", first).x(), cloud.point_pos("P01", first).y())[0], "P03")

        def test_a_click_or_enter_in_the_cloud_offers_the_moment(self):
            w = self.window()
            self.on_tab(w, sc.TWO_VALUES)
            w.together_btn.setChecked(True)
            pump()
            cloud = w.cloud
            heard = Heard(cloud.pointClicked)
            far = start_of(1) + 11 * 60
            click(cloud, cloud.point_pos("P02", far) + QPointF(0, 4))
            self.assertEqual(heard.got, [("P02", far)])
            self.assertEqual(w.moment_label.text(), "P02 at 10:11 on 4 Mar 2031")
            click(cloud, cloud.plot_rect().topLeft() + QPointF(2, 40))
            self.assertEqual(len(heard.got), 1)
            w.highlight_box.setCurrentIndex(2)
            cloud.clearFocus()
            cloud.forget_marks()
            cloud.setFocus(Qt.FocusReason.TabFocusReason)
            pump()
            self.assertEqual(cloud.marker, ("P02", start_of(1)), "the keys start with the chosen participant")
            press(cloud, Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Return)
            self.assertEqual(heard.got[-1], ("P03", start_of(2) + 60))
            for picture, colour in (("P03", theme.current().accent_text), ("P02", charts._quiet(theme.current()))):
                w.highlight_box.setCurrentIndex(3)
                cloud.clearFocus()
                QCoreApplication.sendEvent(cloud, QEvent(QEvent.Type.Leave))
                cloud.forget_marks()
                at = cloud.point_pos(picture, start_of(int(picture[1:]) - 1) + 11 * 60).toPoint()
                self.assertEqual(cloud.grab().toImage().pixelColor(at).name(), colour, picture)

        def test_the_two_choosers_are_grouped_by_device_and_the_same_value_twice_gets_a_sentence(self):
            w = self.window()
            self.on_tab(w, sc.TWO_VALUES)
            model = w.a_box.model()
            rows = [(model.item(i).text(), model.item(i).data(Qt.ItemDataRole.UserRole), bool(model.item(i).flags() & Qt.ItemFlag.ItemIsEnabled))
                    for i in range(model.rowCount())]
            self.assertEqual(rows, [("Wristband", None, False), ("Heart rate after screening", HEART, True), ("Steps", STEPS, True),
                                    ("Phone GPS", None, False), ("Walking speed", SPEED, True), ("Air sensor", None, False),
                                    ("Air temperature at the air sensor", AIR, True)])
            press(w.a_box, Qt.Key.Key_Up)
            self.assertEqual(w.a_box.currentData(), STEPS, "the arrow keys step over the device names")
            w.swap_btn.click()
            self.assertEqual(w.pair(), (HEART, STEPS))
            w.b_box.setCurrentIndex(w.b_box.findData(HEART))
            for tab, label in ((sc.TWO_VALUES, w.two_sentence), (sc.OVER_TIME, w.lines_sentence), (sc.TABLE, w.table_sentence)):
                self.on_tab(w, tab)
                self.assertEqual((label.isVisible(), label.text()), (True, sc.SAME_VALUE))
            self.assertFalse(w.copy_btn.isEnabled())
            self.assertFalse(w.copy_table())

    # -------------------------------------------------------------------------------------------------------------------------- over time
    class OverTime(QtCase):
        def gappy(self) -> StudyTable:
            table = plain_table()
            for r in table.rows:
                if r["participant"] == "P01" and r["time_utc"] in ("2031-03-04T08:05:00Z", "2031-03-04T08:07:00Z"):
                    r["gps_speed_ms"] = None
            return table

        def test_two_pictures_one_above_the_other_with_the_walk_shaded_and_gaps_not_joined(self):
            w = self.window(self.gappy())
            self.on_tab(w, sc.OVER_TIME)
            lines = w.lines
            self.assertIs(w.lines_stack.currentWidget(), lines)
            s = start_of(0)
            self.assertEqual(lines.pid, "P01")
            self.assertEqual(len(lines.minutes), 16, "every minute of the table, also before and after the walk")
            self.assertEqual(lines.walk_spans(), [(s, s + 12 * 60)])
            self.assertEqual(lines.segments(0), [[s + 60 * i for i in range(5)], [s + 360], [s + 60 * i for i in range(8, 12)]])
            self.assertEqual(lines.segments(1), [[s + 60 * i for i in range(-2, 14)]])
            self.assertIsNone(lines.point_pos(0, s + 300))
            self.assertTrue(lines.mark_outside, "with walk minutes only, the rest is drawn grey")
            self.assertEqual(lines.legend_text(), "4 Mar 2031, local time.  Shaded: the walk.  A gap: no value.  Grey line: outside the walk, "
                                                  "not used in the numbers.")
            top, bottom = lines.plot_rect(0), lines.plot_rect(1)
            self.assertLess(top.bottom(), bottom.top() - 10)
            self.assertEqual((top.left(), top.width()), (bottom.left(), bottom.width()), "one time axis")
            self.assertEqual([lines.a.title, lines.b.title], ["Walking speed (m/s)", "Heart rate after screening (bpm)"])
            self.assertIn("09:05", [label for _, label in lines.time_ticks()])
            w.walk_box.setChecked(False)
            self.assertFalse(w.lines.mark_outside)
            self.assertNotIn("Grey line", w.lines.legend_text())

        def test_the_warm_up_of_the_air_sensor_can_be_left_out_and_the_delay_moves_nothing(self):
            w = self.window()
            self.chosen(w, AIR, HEART, sc.OVER_TIME)
            s = start_of(0)
            before = w.lines.minutes
            w.warmup_box.setChecked(True)
            self.assertEqual(w.lines.segments(0), [[s - 120, s - 60], [s + 60 * i for i in range(3, 14)]])
            self.assertEqual(w.lines.segments(1)[0][0], s - 120, "only the air sensor's values are taken away")
            w.warmup_box.setChecked(False)
            self.assertEqual(w.lines.minutes, before)
            self.assertEqual(w.lines_note.text(), "Click a minute to see that moment in the video.")
            w.lag_box.setValue(5)
            self.assertEqual(w.lines.minutes, before)
            self.assertEqual(w.lines_note.text(), "Both values at their own times: the delay of 5 minutes does not move this picture.")

        def test_the_mouse_shows_both_values_and_a_click_or_enter_offers_the_minute(self):
            w = self.window(self.gappy())
            w.lag_box.setValue(2)
            self.on_tab(w, sc.OVER_TIME)
            lines = w.lines
            s = start_of(0)
            at = QPointF(lines.x_of(s + 330), lines.plot_rect(1).center().y())
            text = tool_tip_at(lines, at)
            for part in ("P01, 09:05 (in the walk)", "Walking speed: no value", "Heart rate after screening: 105 bpm"):
                self.assertIn(part, text)
            self.assertIn("(outside the walk)", tool_tip_at(lines, QPointF(lines.x_of(s - 90), at.y())))
            heard, asked = Heard(lines.minuteClicked), Heard(w.moment_requested)
            click(lines, at)
            self.assertEqual(heard.got, [("P01", s + 300)])
            self.assertEqual(w.moment_label.text(), "P01 at 09:05 on 4 Mar 2031", "over time there is no second time")
            w.moment_btn.click()
            self.assertEqual(asked.got, [("P01", s + 300)])
            click(lines, QPointF(5, 5))
            self.assertEqual(len(heard.got), 1)
            lines.clearFocus()
            lines.forget_marks()
            lines.setFocus(Qt.FocusReason.TabFocusReason)
            pump()
            self.assertEqual(lines.marker, s - 120)
            press(lines, Qt.Key.Key_Right, Qt.Key.Key_PageDown)
            self.assertEqual(lines.marker, s + 540)
            press(lines, Qt.Key.Key_End, Qt.Key.Key_Right)
            self.assertEqual(lines.marker, s + 13 * 60)
            press(lines, Qt.Key.Key_Home, Qt.Key.Key_Left, Qt.Key.Key_Enter)
            self.assertEqual(heard.got[-1], ("P01", s - 120))

        def test_a_long_walk_is_drawn_without_a_wait(self):
            rnd = random.Random(3)
            table = table_of([row("P01", T0 + 60 * i, emp_hr_clean=rnd.uniform(60, 160), gps_speed_ms=rnd.uniform(0, 2)) for i in range(600)])
            w = self.window(table, size=(1400, 900))
            self.on_tab(w, sc.OVER_TIME)
            self.assertEqual(len(w.lines.segments(0)[0]), 600)
            best = 1e9
            for _ in range(3):
                started = time.perf_counter()
                image = w.lines.grab()
                best = min(best, time.perf_counter() - started)
            self.assertLess(best, 0.2, "the picture is drawn again at every minute that the mouse passes")
            self.assertFalse(image.isNull())

        def test_the_participant_is_chosen_from_those_ticked(self):
            w = self.window()
            self.on_tab(w, sc.OVER_TIME)
            self.assertEqual([w.person_box.itemText(i) for i in range(4)], [f"P0{i} (4 Mar 2031)" for i in range(1, 5)])
            w.person_box.setCurrentIndex(2)
            self.assertEqual((w.lines.pid, w.lines.minutes[2][0]), ("P03", start_of(2)))
            w.set_participants(["P01", "P03"])
            self.assertEqual((w.person_box.count(), w.lines.pid), (2, "P03"), "the one shown stays")
            w.set_participants(["P01", "P02"])
            self.assertEqual(w.lines.pid, "P01")

    # -------------------------------------------------------------------------------------------------------------------------- the table, copy, save
    class MinutesTable(QtCase):
        def column(self, w, number: int) -> list:
            return [w.model.data(w.model.index(i, number)) for i in range(w.model.rowCount())]

        def test_the_minutes_behind_the_pair(self):
            w = self.window()
            self.on_tab(w, sc.TABLE)
            self.assertEqual(w.model.rowCount(), 44)
            self.assertEqual(w.table_count.text(), "44 minutes with both values")
            self.assertEqual([w.model.headerData(i, Qt.Orientation.Horizontal) for i in range(w.model.columnCount())],
                             ["Participant", "Local time", "Walking speed\n(m/s)", "Heart rate after screening\n(bpm)"])
            self.assertEqual([w.model.data(w.model.index(13, i)) for i in range(4)], ["P02", "2031-03-04 10:01", "1.01", "99"])
            self.on_tab(w, sc.TWO_VALUES)
            self.assertEqual(sum(len(p.points) for p in w.grid.canvas.panels), 44, "the same minutes as in the pictures")
            w.lag_box.setValue(2)
            self.on_tab(w, sc.TABLE)
            self.assertEqual(w.model.rowCount(), 36)
            self.assertEqual(w.model.columnCount(), 5)
            self.assertEqual([w.model.data(w.model.index(0, i)) for i in range(5)],
                             ["P01", "2031-03-04 09:00", "1", "102", "2031-03-04 09:02"])
            w.set_participants(["P04"])
            self.assertEqual((w.model.rowCount(), w.table_count.text()), (6, "6 minutes with both values"))
            w.walk_box.setChecked(False)
            self.chosen(w, AIR, HEART, sc.TABLE)
            self.assertEqual(w.model.rowCount(), 10, "12 minutes of the table, 2 of them without a minute 2 minutes later")

        def test_numbers_sort_as_numbers_and_a_row_offers_its_moment(self):
            values = [(10.0, 1.0), (9.0, 3.0), (100.0, 2.0), (11.0, 4.0)]
            table = table_of([row("P01", T0 + 60 * i, emp_steps=a, gps_speed_ms=b) for i, (a, b) in enumerate(values)]
                             + [row("P02", T0 + 60 * i, emp_steps=a + 0.5, gps_speed_ms=b) for i, (a, b) in enumerate(values)])
            w = self.window(table)
            self.chosen(w, STEPS, SPEED, sc.TABLE)
            self.assertEqual(self.column(w, 2)[:4], ["10", "9", "100", "11"])
            w.view.sortByColumn(2, Qt.SortOrder.AscendingOrder)
            self.assertEqual(self.column(w, 2), ["9", "9.5", "10", "10.5", "11", "11.5", "100", "100.5"])
            w.view.sortByColumn(2, Qt.SortOrder.DescendingOrder)
            self.assertEqual(self.column(w, 2)[:3], ["100.5", "100", "11.5"])
            w.view.sortByColumn(1, Qt.SortOrder.AscendingOrder)
            self.assertEqual(self.column(w, 0)[:4], ["P01", "P02", "P01", "P02"])
            w.view.sortByColumn(0, Qt.SortOrder.DescendingOrder)
            self.assertEqual((self.column(w, 0)[0], self.column(w, 1)[0]), ("P02", "2031-03-04 09:00"), "within a participant still in time order")
            header = w.view.horizontalHeader()
            click(header.viewport(), QPointF(header.sectionViewportPosition(2) + 20, header.height() / 2))
            self.assertEqual(self.column(w, 2)[0], "9")
            w.lag_box.setValue(1)
            self.assertEqual(self.column(w, 2)[0], "9", "the order stays after a change")
            w.lag_box.setValue(0)
            heard = Heard(w.moment_requested)
            click(w.view.viewport(), QPointF(w.view.visualRect(w.model.index(0, 0)).center()))
            self.assertEqual(w.moment_label.text(), "P01 at 09:01 on 4 Mar 2031")
            w.moment_btn.click()
            self.assertEqual(heard.got, [("P01", T0 + 60)])
            w.moment_close.click()
            w.view.setFocus()
            w.view.setCurrentIndex(w.model.index(1, 0))
            press(w.view, Qt.Key.Key_Return)
            self.assertEqual(w.moment(), (w.model.rows[1].pid, w.model.rows[1].minute_s))
            w.view.sortByColumn(2, Qt.SortOrder.DescendingOrder)
            w.nobody_action.trigger()
            self.assertEqual(w.model.rowCount(), 0)
            w.everyone_action.trigger()
            self.assertEqual(self.column(w, 2)[0], "100.5", "the order is still the chosen one")
            self.assertEqual((header.sortIndicatorSection(), header.sortIndicatorOrder()), (2, Qt.SortOrder.DescendingOrder))
            w.lag_box.setValue(1)
            w.view.sortByColumn(4, Qt.SortOrder.DescendingOrder)
            w.lag_box.setValue(0)
            self.assertEqual((header.sortIndicatorSection(), header.sortIndicatorOrder()), (0, Qt.SortOrder.AscendingOrder),
                             "the column it was sorted by is gone")
            self.assertEqual((self.column(w, 0)[0], self.column(w, 1)[0]), ("P01", "2031-03-04 09:00"))

        def test_copy_gives_the_text_of_the_export_and_cells_for_a_spreadsheet(self):
            w = self.window()
            self.on_tab(w, sc.TABLE)
            self.assertEqual([w.kind_box.itemText(i) for i in range(2)], [study_exportui.EXCEL_CHOICE, study_exportui.STANDARD_CHOICE])
            w.kind_box.setCurrentIndex(0)
            w.copy_btn.click()
            data = QGuiApplication.clipboard().mimeData()
            self.assertFalse(shiboken6.createdByPython(data), "a data object made by Python and left there crashes the program when it quits")
            self.assertEqual(w.message.text(), "Copied 44 minutes to the clipboard.")
            lines = data.text().split("\r\n")
            self.assertEqual(lines[:3], ["participant;time_local;gps_speed_ms;emp_hr_clean", "P01;2031-03-04T09:00:00+01:00;1,0;100,0",
                                         "P01;2031-03-04T09:01:00+01:00;1,01;101,0"])
            self.assertEqual((len(lines), lines[-1]), (46, ""))
            self.assertIn("<table><tr><td>participant</td><td>time_local</td>", data.html())
            self.assertIn("<td>1,01</td><td>101,0</td>", data.html())
            w.kind_box.setCurrentIndex(1)
            w.lag_box.setValue(2)
            self.assertFalse(w.message.isVisible(), "news about the earlier numbers goes when they change")
            w.show_message("from the study window")
            w.lag_box.setValue(1)
            self.assertEqual(w.message.text(), "from the study window", "other news stays")
            w.lag_box.setValue(2)
            w.view.sortByColumn(2, Qt.SortOrder.DescendingOrder)
            self.assertTrue(w.copy_table())
            lines = QGuiApplication.clipboard().text().split("\n")
            self.assertEqual(lines[:2], ["participant,time_local,gps_speed_ms,emp_hr_clean,time_local_second",
                                         "P01,2031-03-04T09:09:00+01:00,1.09,111.0,2031-03-04T09:11:00+01:00"])
            self.assertEqual(len(lines), 38)
            self.assertNotIn("\r", "".join(lines))

        def test_save_writes_the_table_and_its_notes_where_the_person_chooses(self):
            root, out = fresh("study"), fresh("out")
            out.mkdir()
            info, asked = made_up_info(root), []

            def choose(parent, start):
                asked.append(start)
                return str(out / "pairs")
            w = self.window(info=info, choose_save=choose)
            w.lag_box.setValue(2)
            w.warmup_box.setChecked(True)
            w.set_participants(["P01", "P02"])
            self.on_tab(w, sc.TABLE)
            w.kind_box.setCurrentIndex(0)
            self.assertTrue(w.save_btn.isEnabled())
            w.save_btn.click()
            self.assertEqual(Path(asked[0]).name, f"{root.name} gps_speed_ms and emp_hr_clean.csv")
            self.assertEqual(sorted(os.listdir(out)), ["pairs.csv", "pairs_notes.txt"])
            raw = (out / "pairs.csv").read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbfparticipant;time_local;gps_speed_ms;emp_hr_clean;time_local_second\r\n"), raw[:120])
            self.assertEqual(raw.count(b"\r\n"), 21)
            self.assertIn(b"P02;2031-03-04T10:00:00+01:00;1,0;98,0;2031-03-04T10:02:00+01:00\r\n", raw)
            notes = (out / "pairs_notes.txt").read_text(encoding="utf-8")
            for part in ("the minute 2 minutes later than time_local", "Only the minutes of the walk.", "warm-up were left out",
                         "Participants chosen: P01, P02.", "- P01, 4 Mar 2031"):
                self.assertIn(part, notes)
            self.assertNotIn("P03", notes)
            self.assertNotIn(str(root), notes)
            self.assertIn("The table was saved:", w.message.text())
            self.assertEqual(os.listdir(root / "data"), [])

        def test_nothing_is_saved_among_the_files_of_the_study_after_a_cancel_or_without_the_study(self):
            root = fresh("study")
            info = made_up_info(root)
            target = [str(root / "data" / "pairs.csv")]
            w = self.window(info=info, choose_save=lambda parent, start: target[0])
            self.on_tab(w, sc.TABLE)
            self.assertFalse(w.save_table())
            self.assertIn("cannot be saved in the folder that holds the study data", w.message.text())
            self.assertEqual(os.listdir(root / "data"), [])
            w.show_message("")
            target[0] = ""
            self.assertFalse(w.save_table())
            self.assertFalse(w.message.isVisible(), "a closed save dialog is no news")
            without = self.window(choose_save=lambda parent, start: self.fail("not asked"))
            self.on_tab(without, sc.TABLE)
            self.assertFalse(without.save_btn.isEnabled())
            self.assertIn("needs the study folder", without.save_btn.toolTip())
            self.assertFalse(without.save_table())
            self.assertTrue(without.copy_btn.isEnabled())

        def test_a_time_change_saved_elsewhere_marks_the_window_and_nothing_is_taken(self):
            for during in (False, True):
                root, out = fresh("study"), fresh("out")
                out.mkdir()
                info, asked = made_up_info(root), []

                def change():
                    study_corrections.add(str(root), "gps", DAY, "P01", 60, "made up")

                def choose(parent, start):
                    asked.append(start)
                    if during:
                        change()
                    return str(out / "pairs.csv")
                w = self.window(info=info, choose_save=choose)
                self.on_tab(w, sc.TABLE)
                if not during:
                    change()
                self.assertFalse(w.save_table())
                self.assertEqual(len(asked), 1 if during else 0)
                self.assertEqual(os.listdir(out), [])
                self.assertTrue(w.is_out_of_date)
                self.assertEqual((w.banner.isVisible(), w.banner.text()), (True, sc.OUT_OF_DATE))
                QGuiApplication.clipboard().setText("before")
                self.assertFalse(w.copy_table())
                self.assertEqual(QGuiApplication.clipboard().text(), "before")

        def test_a_time_change_saved_elsewhere_is_noticed_as_soon_as_the_window_is_used_again(self):
            def activate(w):
                QCoreApplication.sendEvent(w, QEvent(QEvent.Type.WindowActivate))

            def pick(w):
                click(w.grid.canvas, w.grid.canvas.point_pos("P01", start_of(0)))
            ways = {"the window comes to the front": activate, "a filter": lambda w: w.walk_box.setChecked(False),
                    "the delay": lambda w: w.lag_box.setValue(2), "another tab": lambda w: w.show_tab(sc.TABLE),
                    "another value": lambda w: w.set_pair(AIR, STEPS), "all together": lambda w: w.together_btn.setChecked(True),
                    "a dot": pick}
            for what, use in ways.items():
                root = fresh("study")
                w = self.window(info=made_up_info(root))
                self.on_tab(w, sc.TWO_VALUES)
                activate(w)
                self.assertFalse(w.is_out_of_date, "nothing has changed")
                study_corrections.add(str(root), "gps", DAY, "P01", 60, "made up")
                use(w)
                pump()
                self.assertTrue(w.is_out_of_date, what)
                self.assertEqual((w.banner.isVisible(), w.banner.text()), (True, sc.OUT_OF_DATE), what)
                self.assertFalse(w.moment_bar.isVisible() or w.pages.isEnabled() or w.filters.isEnabled(), what)
                self.assertTrue(w.grid.canvas.dimmed and w.matrix.canvas.dimmed, what)

    # -------------------------------------------------------------------------------------------------------------------------- filters, news, new data
    class FiltersAndData(QtCase):
        def test_the_filters_change_every_tab(self):
            w = self.window()
            self.assertEqual((w.walk_box.isChecked(), w.warmup_box.isChecked(), w.lag_box.value()), (True, False, 0))
            self.assertEqual(w.people_btn.text(), "Participants: all 4")
            self.chosen(w, AIR, HEART)
            self.assertEqual(w.grid.canvas.panels[0].header, "P01 - rank correlation +1.00 (12 min)")
            w.walk_box.setChecked(False)
            self.assertEqual(w.grid.canvas.panels[0].n, 16)
            self.assertNotIn("+1.00 (", w.grid.canvas.panels[0].header)
            w.walk_box.setChecked(True)
            w.warmup_box.setChecked(True)
            self.assertEqual(w.grid.canvas.panels[0].header, "P01 - too few minutes (9 min)")
            self.assertTrue(w.summary_label.text().startswith("Too few minutes"))
            self.on_tab(w, sc.OVERVIEW)
            self.assertEqual(w.matrix.canvas.cell_text(AIR, HEART), "\u2013")
            self.on_tab(w, sc.TABLE)
            self.assertEqual(w.model.rowCount(), 9 + 9 + 9 + 5)

        def test_the_participants_are_ticked_in_a_menu_that_stays_open(self):
            w = self.window()
            self.assertIs(w.people_btn.menu(), w.people_menu)
            actions = w.people_actions
            self.assertEqual([a.text() for a in actions.values()], [f"P0{i} (4 Mar 2031)" for i in range(1, 5)])
            self.on_tab(w, sc.TWO_VALUES)
            actions["P02"].trigger()
            self.assertEqual(w.people_btn.text(), "Participants: 3 of 4")
            self.assertEqual(w.summary_label.text(), "Median over 2 people: +1.00; 2 of 2 in the same direction")
            self.assertEqual([p.pid for p in w.grid.canvas.panels], ["P01", "P03", "P04"])
            menu = w.people_menu
            menu.popup(w.mapToGlobal(QPoint(10, 40)))
            pump()
            menu.setActiveAction(actions["P03"])
            press(menu, Qt.Key.Key_Space)
            self.assertTrue(menu.isVisible())
            self.assertFalse(actions["P03"].isChecked())
            click(menu, QPointF(menu.actionGeometry(actions["P04"]).center()))
            self.assertTrue(menu.isVisible(), "a click ticks and leaves the menu open")
            self.assertEqual(w.chosen_participants(), ["P01"])
            menu.close()
            w.everyone_action.trigger()
            self.assertEqual((w.chosen_participants(), w.people_btn.text()), (list(PLAN), "Participants: all 4"))

        def test_nobody_chosen_is_a_sentence_on_every_tab(self):
            w = self.window()
            w.nobody_action.trigger()
            self.assertEqual(w.people_btn.text(), "Participants: none")
            for tab, label in ((sc.OVERVIEW, w.matrix_sentence), (sc.TWO_VALUES, w.two_sentence), (sc.OVER_TIME, w.lines_sentence),
                               (sc.TABLE, w.table_sentence)):
                self.on_tab(w, tab)
                self.assertEqual((label.isVisible(), label.text()), (True, sc.NOBODY), tab)
            w.together_btn.setChecked(True)
            self.on_tab(w, sc.TWO_VALUES)
            self.assertEqual((w.two_sentence.text(), w.summary_label.text()), (sc.NOBODY, ""))
            self.assertFalse(w.copy_table())
            w.everyone_action.trigger()
            self.assertIs(w.two_stack.currentWidget(), w.cloud)

        def test_tables_that_cannot_be_compared_say_so(self):
            one = table_of([row("P01", T0 + 60 * i, emp_hr_clean=100.0 + i) for i in range(12)])
            nothing = table_of([row("P01", T0)])
            for table, words in ((StudyTable(list(study_table.COLUMNS)), sc.NO_ROWS), (StudyTable(), sc.NO_ROWS), (nothing, sc.NO_VALUES),
                                 (one, "Only one measurement has values (Heart rate after screening), so there is nothing to compare it with.")):
                w = self.window(table)
                for tab in range(4):
                    self.on_tab(w, tab)
                    self.assertEqual((w.problem_label.isVisible(), w.problem_label.text()), (True, words))
                self.assertFalse(w.filters.isEnabled())
                self.assertFalse(w.copy_table())
                self.assertFalse(w.save_table())
                self.assertTrue(w.caveat.isVisible())
                w.set_table(plain_table())
                self.assertTrue(w.filters.isEnabled() and not w.problem_label.isVisible())
                w.set_table(table)
                self.assertEqual(w.problem_label.text(), words)

        def test_out_of_date_is_said_at_once_and_nothing_is_taken_from_the_old_numbers(self):
            w = self.window(info=made_up_info(fresh("study")))
            self.on_tab(w, sc.TWO_VALUES)
            canvas = w.grid.canvas
            click(canvas, canvas.point_pos("P01", start_of(0)))
            self.assertTrue(w.moment_bar.isVisible())
            heard, picked = Heard(w.moment_requested), Heard(w.grid.pointClicked)
            w.mark_out_of_date()
            pump()
            self.assertTrue(w.is_out_of_date)
            self.assertEqual((w.banner.isVisible(), w.banner.text()), (True, sc.OUT_OF_DATE))
            self.assertIn("Out of date", w.banner.text())
            self.assertFalse(w.moment_bar.isVisible())
            self.assertFalse(w.filters.isEnabled() or w.pages.isEnabled() or w.pair_bar.isEnabled())
            self.assertTrue(all(p.canvas.dimmed for p in (w.matrix, w.grid, w.cloud, w.lines)))
            click(canvas, canvas.point_pos("P01", start_of(0)))
            press(canvas, Qt.Key.Key_Right, Qt.Key.Key_Return)
            w.moment_btn.click()
            self.assertEqual((heard.got, picked.got, w.moment_bar.isVisible()), ([], [], False))
            self.assertEqual(tool_tip_at(canvas, canvas.point_pos("P01", start_of(0))), "")
            for tab in range(4):
                self.on_tab(w, tab)
                self.assertTrue(w.banner.isVisible())
            self.assertFalse(w.copy_btn.isEnabled() or w.save_btn.isEnabled())
            self.on_tab(w, sc.OVERVIEW)
            self.assertTrue(w.matrix.canvas.dimmed)
            w.mark_out_of_date("Made-up words.")
            self.assertEqual(w.banner.text(), "Made-up words.")
            w.set_table(plain_table(), info=made_up_info(fresh("study")))
            pump()
            self.assertFalse(w.is_out_of_date or w.banner.isVisible() or w.matrix.canvas.dimmed)
            self.assertTrue(w.filters.isEnabled() and w.pages.isEnabled())
            self.on_tab(w, sc.TABLE)
            self.assertTrue(w.copy_btn.isEnabled() and w.save_btn.isEnabled())

        def test_new_data_keep_what_was_chosen_where_it_still_exists(self):
            w = self.window()
            w.set_participants(["P01", "P03", "P04"])
            w.walk_box.setChecked(False)
            w.lag_box.setValue(1)
            w.set_overview_values([HEART, AIR, STEPS])
            self.chosen(w, AIR, STEPS, sc.TABLE)
            changed = plain_table()
            for r in changed.rows:
                if r["emp_hr_clean"] is not None:
                    r["emp_hr_clean"] += 1000
            changed.rows += [row("P05", T0 + 60 * i, emp_hr_clean=90.0 + i, emp_steps=1.0 + i, atmo_temp_c=2.0 + i) for i in range(12)]
            w.show_message("old news")
            w.set_table(changed, names={AIR: ("Air warmth", "degC")})
            pump()
            self.assertEqual(w.tabs.currentIndex(), sc.TABLE)
            self.assertEqual(w.chosen_participants(), ["P01", "P03", "P04", "P05"], "a new participant is ticked, an unticked one stays so")
            self.assertEqual((w.walk_box.isChecked(), w.lag_box.value(), w.pair()), (False, 1, (AIR, STEPS)))
            self.assertEqual(w.overview_values(), [HEART, STEPS, AIR])
            self.assertEqual(w.model.headerData(2, Qt.Orientation.Horizontal), "Air warmth\n(degC)")
            self.assertFalse(w.message.isVisible())
            self.on_tab(w, sc.OVERVIEW)
            self.assertEqual([v.label for v in w.matrix.canvas.variables], ["Heart rate after screening", "Steps", "Air warmth"])
            without = plain_table()
            for r in without.rows:
                r["emp_steps"] = r["atmo_temp_c"] = None
            w.set_table(without)
            pump()
            self.assertEqual(w.overview_values(), [HEART])
            self.assertEqual(w.matrix_sentence.text(), sc.TOO_FEW_VALUES)
            first, second = w.pair()
            self.assertTrue(first != second and {first, second} <= {HEART, SPEED}, (first, second))

        def test_the_caveat_is_always_there_and_the_words_stay_plain(self):
            banned = re.compile(r"\bsignifican|\bp[- ]?values?\b|\binfluenc|\bcaus(?:e|es|ed|al|ality|ation)\b|\bspearman|\brho\b|\bpredict|\beffects?\b|"
                                r"\bpearson|\bregression|(?<!rank )\bcorrelat", re.IGNORECASE)
            texts: set = set()

            def gather(w):
                for part in [w, *w.findChildren(QWidget)]:
                    texts.update((part.toolTip(), part.accessibleName(), part.accessibleDescription()))
                    if isinstance(part, (QLabel, QAbstractButton)):
                        texts.add(part.text())
                    if isinstance(part, QComboBox):
                        texts.update(part.itemText(i) for i in range(part.count()))
                for item in w.value_items().values():
                    texts.update((item.text(0), item.toolTip(0)))
                canvas = w.matrix.canvas
                texts.update(canvas.legend_lines())
                texts.update(line for a in w.overview_values() for b in w.overview_values() if a != b for line in canvas.tip_lines((a, b)))
                for panel in w.grid.canvas.panels:
                    texts.add(panel.header)
                    texts.update(line for point in panel.points for line in w.grid.canvas.tip_lines((panel.pid, point[0])))
                texts.update([*w.grid.titles(), *w.cloud.titles(), w.grid.more_words(), *(t for _, t in w.cloud.legend()), w.lines.legend_text(),
                              w.moment_label.text()])
                texts.update(line for m in w.lines.minutes for line in w.lines.tip_lines(m[0]))
                texts.update(str(w.model.headerData(i, Qt.Orientation.Horizontal, role)) for i in range(w.model.columnCount())
                             for role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole))
            w = self.window(lively_table(names=MANY), info=made_up_info(fresh("study")))
            w.set_overview_values(MANY[-20:])
            for lag, people in ((0, None), (4, None), (0, ["P05"]), (0, [])):
                w.lag_box.setValue(lag)
                if people is not None:
                    w.set_participants(people)
                for together in (False, True):
                    w.together_btn.setChecked(together) if together else w.each_btn.setChecked(True)
                    for tab in range(4):
                        self.on_tab(w, tab)
                        self.assertTrue(w.caveat.isVisible())
                        self.assertEqual(w.caveat.text(), sc.CAVEAT)
                        gather(w)
            texts.update([sc.OUT_OF_DATE, sc.NO_ROWS, sc.NO_VALUES, sc.NO_PAIRS, sc.SAME_VALUE, sc.TOO_FEW_VALUES, sc.WORKING])
            self.assertEqual(sc.CAVEAT, "These numbers describe how values moved together in these walks. Minutes next to each other are alike, and moving "
                                        "together does not show that one thing causes another.")
            texts.discard(sc.CAVEAT)
            self.assertGreater(len(texts), 500)
            self.assertEqual([t for t in texts if banned.search(t)], [])
            self.assertEqual(w.explanation.text(), sc.EXPLANATION)
            self.assertEqual(sc.EXPLANATION.count("."), 1, "one sentence")
            self.assertIn("rank correlation", sc.EXPLANATION)

        def test_the_keys_pressed_here_stay_here(self):
            w = self.window()
            for key in (Qt.Key.Key_Space, Qt.Key.Key_A, Qt.Key.Key_Left, Qt.Key.Key_Delete, Qt.Key.Key_1):
                event = QKeyEvent(QEvent.Type.ShortcutOverride, key, Qt.KeyboardModifier.NoModifier)
                event.ignore()
                QCoreApplication.sendEvent(w.matrix.canvas, event)
                self.assertTrue(event.isAccepted(), key)
            self.assertTrue(w.isWindow())
            parent = QWidget()
            self.keep.append(parent)
            child = sc.CompareWindow(plain_table(), self.themes, parent, background=False)
            self.keep.insert(0, child)
            self.assertTrue(child.isWindow(), "a window of its own, also with a parent")
            self.assertEqual(sc.CompareWindow(plain_table(), None, background=False).windowTitle(), "GazeWake - compare values")

        def test_tab_reaches_every_control_and_picture_in_turn(self):
            w = self.window(info=made_up_info(fresh("study")))
            w.activateWindow()
            pump()
            always = [w.people_btn, w.walk_box, w.warmup_box, w.lag_box, w.tabs]
            pair = [w.a_box, w.b_box, w.swap_btn]
            for tab, together, wanted in ((sc.OVERVIEW, False, [w.chooser, w.usual_btn, w.none_btn, w.matrix.canvas]),
                                          (sc.TWO_VALUES, False, [*pair, w.each_btn, w.grid.canvas]),
                                          (sc.TWO_VALUES, True, [*pair, w.each_btn, w.highlight_box, w.cloud]),     # the two choices are entered once
                                          (sc.OVER_TIME, False, [*pair, w.person_box, w.lines]),
                                          (sc.TABLE, False, [*pair, w.kind_box, w.copy_btn, w.save_btn, w.view])):
                w.together_btn.setChecked(True) if together else w.each_btn.setChecked(True)
                self.on_tab(w, tab)
                w.people_btn.setFocus()
                reached = [QApplication.focusWidget()]
                for _ in range(24):
                    press(QApplication.focusWidget(), Qt.Key.Key_Tab)
                    reached.append(QApplication.focusWidget())
                    if reached[-1] is w.people_btn:
                        break
                order = [reached.index(part) if part in reached else -1 for part in always + wanted]
                self.assertEqual(order, sorted(order), (tab, together, [type(r).__name__ for r in reached]))
                self.assertNotIn(-1, order, (tab, together, [type(r).__name__ for r in reached]))
            self.on_tab(w, sc.TWO_VALUES)
            w.each_btn.setChecked(True)
            w.each_btn.setFocus()
            press(w.each_btn, Qt.Key.Key_Right)
            self.assertTrue(w.together_btn.isChecked(), "the arrow keys choose between them")
            self.assertIs(w.two_stack.currentWidget(), w.cloud)

        def test_on_a_small_laptop_screen_the_window_fits_and_scrolls(self):
            with mock.patch.dict(os.environ, {"GAZEWAKE_QT_SCREEN": "1366x768@1.5"}):          # 911 x 512, the task bar taken off: 911 x 472
                w = sc.CompareWindow(lively_table(), self.themes, background=False)
            self.keep.append(w)
            w.show()
            pump()
            self.assertLessEqual(w.height(), 472)
            self.assertLessEqual(w.width(), 911)
            self.on_tab(w, sc.TWO_VALUES)
            down = w.scroller.verticalScrollBar()
            self.assertGreater(down.maximum(), 0, "what does not fit is reached by scrolling")
            self.assertEqual(w.body.height(), 560, "the pictures are not squeezed below the smallest size they were drawn for")
            w.resize(895, 432)                                            # what a window of the study screen gets there
            pump()
            self.assertEqual(w.scroller.horizontalScrollBar().maximum(), 0, "only up and down")

            def seen(part) -> bool:
                view = w.scroller.viewport()
                return view.rect().contains(QRect(part.mapTo(view, QPoint(0, 0)), part.size()))
            down.setValue(0)
            w._offer_moment("P01", start_of(0) + 300, 0)
            pump()
            pump()
            self.assertTrue(seen(w.moment_btn), "the bar that was just offered is brought into view")
            down.setValue(0)
            w.show_message("[?] The moment was not shown.")
            pump()
            pump()
            self.assertTrue(seen(w.message), "so is a line of news")
            down.setValue(down.maximum())
            pump()
            self.assertTrue(seen(w.caveat))

        def test_in_a_window_of_the_usual_size_nothing_scrolls(self):
            w = self.window(lively_table(), size=(890, 560))
            for tab in range(4):
                self.on_tab(w, tab)
                self.assertEqual((w.scroller.verticalScrollBar().maximum(), w.scroller.horizontalScrollBar().maximum()), (0, 0), tab)

        def test_values_that_people_of_one_day_share_are_pointed_out(self):
            table = lively_table()                                                              # everyone walked on one day
            w = self.window(table)
            self.on_tab(w, sc.TWO_VALUES)
            self.assertNotIn(sc.SHARED_NOTE, w.note_label.text(), "speed and heart rate are each person's own")
            for pair in (("atmo_temp_c", HEART), (SPEED, "ref_tl_c")):
                self.chosen(w, *pair)
                self.assertIn(sc.SHARED_NOTE, w.note_label.text(), pair)
            w.set_participants(["P02"])
            pump()
            self.assertNotIn(sc.SHARED_NOTE, w.note_label.text(), "one person shares with nobody")
            days = [TableParticipant(p.pid, f"2031-03-{4 + i:02d}") for i, p in enumerate(table.participants)]
            other = self.window(StudyTable(table.columns, table.rows, days))
            self.chosen(other, "atmo_temp_c", HEART)
            self.assertNotIn(sc.SHARED_NOTE, other.note_label.text(), "different days share nothing")

        def test_the_tool_tip_of_a_cell_with_shared_values_says_so(self):
            w = self.window(lively_table())
            w.set_overview_values([HEART, SPEED, "atmo_temp_c"])
            self.on_tab(w, sc.OVERVIEW)
            tips = w.matrix.canvas.tip_lines
            self.assertIn(charts.SHARED_TIP, tips((HEART, "atmo_temp_c")))
            self.assertIn(charts.SHARED_TIP, tips(("atmo_temp_c", SPEED)))
            self.assertNotIn(charts.SHARED_TIP, tips((HEART, SPEED)))
            w.set_participants(["P03"])
            self.on_tab(w, sc.OVERVIEW)
            self.assertNotIn(charts.SHARED_TIP, tips((HEART, "atmo_temp_c")))

        def test_nothing_is_clipped_or_drawn_over_anything_from_the_smallest_window_to_a_large_one(self):
            info = made_up_info(fresh("a study with a rather long name"))
            w = self.window(lively_table(20, names=MANY), info=info)
            self.assertEqual((w.minimumWidth(), w.minimumHeight()), sc.SMALLEST)
            self.assertEqual((w.sheet.minimumWidth(), w.sheet.minimumHeight()), sc.MIN_SIZE)
            self.chosen(w, "neon_saccade_peak_velocity_mean_px_s", "neon_fixation_azimuth_mean_deg")
            long_news = ("The table was saved: " + "D:/" + "a long folder name/" * 6 + "pairs.csv\nThe notes about it were saved beside it: pairs_notes.txt\n"
                         "The files of the study were not changed.")
            for size in (sc.MIN_SIZE, (890, 560), (1366, 768), (1920, 1080)):
                w.resize(*size)
                for case in ("plain", "too few", "bar and news", "out of date"):
                    for tab, together in ((0, False), (1, False), (1, True), (2, False), (3, False)):
                        w.together_btn.setChecked(True) if together else w.each_btn.setChecked(True)
                        self.on_tab(w, tab)
                        if case == "too few":
                            w.lag_box.setValue(30)
                        elif case == "bar and news":
                            w.lag_box.setValue(30 if tab != 1 else -1)
                            w.show_message(long_news)
                            w._offer_moment("P20", T0, -30)
                        elif case == "out of date":
                            w.mark_out_of_date()
                        pump()
                        pump()
                        self.check_fits(w, f"{size} {case} tab {tab}")
                    w.show_message("")
                    w._hide_moment()
                    w.lag_box.setValue(0)
                    if case == "out of date":
                        w.set_table(w.table, info=info)

        def check_fits(self, w, where: str) -> None:
            self.assertEqual(w.width() >= sc.MIN_SIZE[0] and w.height() >= sc.MIN_SIZE[1], True, where)
            inside = w.rect()
            seen = [part for part in w.findChildren(QWidget) if part.isVisible() and not part.isWindow()]
            named = [w.banner, w.filters, w.people_btn, w.walk_box, w.warmup_box, w.lag_box, w.tabs, w.a_box, w.b_box, w.swap_btn, w.side, w.chooser,
                     w.usual_btn, w.none_btn, w.how_label, w.matrix, w.each_btn, w.together_btn, w.summary_label, w.highlight_box, w.note_label, w.grid,
                     w.cloud, w.person_box, w.lines_note, w.lines, w.table_count, w.kind_box, w.copy_btn, w.save_btn, w.view, w.message, w.moment_bar,
                     w.moment_label, w.moment_btn, w.moment_close, w.explanation, w.caveat]
            boxes: dict = {}
            for part in named:
                if part not in seen:
                    continue
                box = QRect(part.mapTo(w, QPoint(0, 0)), part.size())
                self.assertTrue(inside.contains(box), (where, part.objectName(), type(part).__name__, box))
                boxes[part] = box
                if isinstance(part, (QPushButton, QCheckBox, QRadioButton)):
                    self.assertGreaterEqual(part.width(), part.sizeHint().width() - 1, (where, part.text()))
                    self.assertGreaterEqual(part.height(), part.sizeHint().height() - 1, (where, part.text()))
                if isinstance(part, QLabel) and part.wordWrap() and part.text():
                    self.assertGreaterEqual(part.height(), part.heightForWidth(part.width()), (where, part.text()))
            parts = list(boxes)
            for i, a in enumerate(parts):
                for b in parts[i + 1:]:
                    if not a.isAncestorOf(b) and not b.isAncestorOf(a):
                        self.assertFalse(boxes[a].intersects(boxes[b]), (where, type(a).__name__, boxes[a], type(b).__name__, boxes[b]))
            if w.moment_bar.isVisible():
                label = w.moment_label
                self.assertLessEqual(label.fontMetrics().horizontalAdvance(label.text()), label.width(), where)
            for box in (w.a_box, w.b_box):
                if box in boxes:
                    self.assertLessEqual(box.fontMetrics().horizontalAdvance(box.currentText()) + 30, box.width(), (where, box.currentText()))

    # -------------------------------------------------------------------------------------------------------------------------- the worker thread
    class OnTheWorker(QtCase):
        def wait_until(self, condition, what: str = "it") -> None:
            for _ in range(4000):
                pump()
                if condition():
                    return
                _TICK.wait(0.005)
            self.fail(f"waited in vain for {what}")

        def test_only_the_overview_asked_for_last_is_worked_out_and_shown(self):
            real, release, calls = study_stats.overview, threading.Event(), []

            def slow(table, names, selection, lag_min):
                calls.append((lag_min, threading.current_thread() is threading.main_thread()))
                if len(calls) == 1:
                    release.wait(20)
                return real(table, names, selection, lag_min)
            with mock.patch.object(study_stats, "overview", slow):
                w = self.window(background=True)
                self.wait_until(lambda: calls, "the first working out")
                self.assertTrue(w.working)
                self.assertEqual((w.matrix_stack.currentWidget(), w.matrix_sentence.text()), (w.matrix_sentence, sc.WORKING))
                for lag in (1, 2):
                    w.lag_box.setValue(lag)
                    idle(sc.DEBOUNCE_MS + 100)
                self.assertEqual(len(calls), 1, "one at a time")
                release.set()
                self.wait_until(lambda: not w.working, "the numbers")
                self.assertEqual(calls, [(0, False), (2, False)])
                self.assertIs(w.matrix_stack.currentWidget(), w.matrix)
                self.assertEqual(w.matrix.canvas.lag_min, 2)
                self.assertEqual(w.matrix.canvas.summaries, real(w.table, w.overview_values(), w.selection(), 2))
                for lag in (3, 4, 5, 2):
                    w.lag_box.setValue(lag)
                self.wait_until(lambda: not w.working, "the numbers")
                self.assertEqual(len(calls), 2, "quick changes end in one question, and what is known is not worked out again")
                w.lag_box.setValue(1)
                self.assertTrue(w.working)
                self.wait_until(lambda: not w.working, "the numbers")
                self.assertEqual((len(calls), w.matrix.canvas.lag_min, w.matrix.canvas.dimmed, w.working_label.isVisible()), (3, 1, False, False))

        def test_new_data_while_working_never_show_the_old_numbers(self):
            real, release, tables = study_stats.overview, threading.Event(), []

            def slow(table, names, selection, lag_min):
                tables.append(table)
                if len(tables) == 1:
                    release.wait(20)
                return real(table, names, selection, lag_min)
            with mock.patch.object(study_stats, "overview", slow):
                w = self.window(background=True)
                self.wait_until(lambda: tables, "the first working out")
                second = lively_table()
                shown = []
                put = w.matrix.set_data
                w.matrix.set_data = lambda *args: (shown.append(args), put(*args))
                w.set_table(second)
                release.set()
                self.wait_until(lambda: not w.working and shown, "the numbers")
                self.assertEqual(len(shown), 1)
                self.assertEqual(shown[0][1], real(second, w.overview_values(), w.selection(), 0))
                self.assertIs(tables[-1], second)

        def test_a_failure_is_said_and_closing_while_working_is_quiet(self):
            for error, words in ((RuntimeError("made up"), "unexpected error (RuntimeError)"), (MemoryError(), "not enough free memory")):
                with mock.patch.object(study_stats, "overview", side_effect=error):
                    w = self.window(background=True)
                    self.wait_until(lambda: not w.working, "the end")
                    self.assertIn(words, w.matrix_sentence.text())
                    self.assertIs(w.matrix_stack.currentWidget(), w.matrix_sentence)
            release, done = threading.Event(), threading.Event()

            def slow(*args):
                release.wait(20)
                done.set()
                return {}
            with mock.patch.object(study_stats, "overview", slow):
                w = sc.CompareWindow(plain_table(), self.themes, background=True)
                w.show()
                pump()
                w.close()
                w.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                pump()
                release.set()
                self.assertTrue(done.wait(20))
                self.wait_until(lambda: not any(worker.is_alive() for worker, _ in sc._RUNNING), "the worker")
                idle(50)

    # -------------------------------------------------------------------------------------------------------------------------- the pictures to look at
    class Pictures(QtCase):
        def test_every_tab_is_drawn_in_both_themes(self):
            folder = Path(os.environ.get(SHOTS_VARIABLE) or fresh("shots"))
            folder.mkdir(parents=True, exist_ok=True)
            made: list = []

            def shot(w, name: str) -> None:
                pump()
                pump()
                image = w.grab()
                path = folder / f"compare_{self.themes.name}_{name}_{w.width()}x{w.height()}.png"
                self.assertTrue(image.save(str(path)), path)
                made.append(path)
            usual, many = lively_table(), lively_table(20, names=MANY)
            for name in ("light", "dark"):
                self.themes.set_choice(name)
                for size in ((890, 560), (1920, 1080)):
                    w = self.window(usual, size=size, info=made_up_info(fresh("walk study")))
                    shot(w, "overview")
                    self.on_tab(w, sc.TWO_VALUES)
                    shot(w, "two_each")
                    w.together_btn.setChecked(True)
                    w.highlight_box.setCurrentIndex(2)
                    shot(w, "two_together")
                    self.on_tab(w, sc.OVER_TIME)
                    shot(w, "over_time")
                    self.on_tab(w, sc.TABLE)
                    shot(w, "table")
                    large = self.window(many, size=size)
                    large.set_overview_values(MANY[:20])
                    shot(large, "many_overview")
                    self.on_tab(large, sc.TWO_VALUES)
                    shot(large, "many_two_each")
                w = self.window(usual, size=(890, 560), info=made_up_info(fresh("walk study")))
                w.matrix.canvas.setFocus(Qt.FocusReason.TabFocusReason)
                press(w.matrix.canvas, Qt.Key.Key_Down)
                shot(w, "overview_marked")
                self.on_tab(w, sc.TWO_VALUES)
                w.lag_box.setValue(5)
                w.grid.canvas.setFocus(Qt.FocusReason.TabFocusReason)
                press(w.grid.canvas, Qt.Key.Key_Right, Qt.Key.Key_Return)
                shot(w, "moment")
                self.on_tab(w, sc.TABLE)
                w.copy_table()
                w._offer_moment("P02", T0 + 1800, 5)
                shot(w, "table_delay")
                w.mark_out_of_date()
                self.on_tab(w, sc.OVER_TIME)
                shot(w, "out_of_date")
                w.set_table(usual)
                w.set_participants([])
                self.on_tab(w, sc.OVERVIEW)
                shot(w, "nobody")
                shot(self.window(StudyTable(list(study_table.COLUMNS)), size=(890, 560)), "empty")
            self.assertEqual(len(made), 2 * (2 * 7 + 6))
            self.assertTrue(all(path.stat().st_size > 3000 for path in made))


if __name__ == "__main__":
    unittest.main()
