"""The "Compare values" window: which measurements of a study's per-minute table went together in the walks, to be seen by eye. It only describes; the numbers
are worked out person by person by study_stats and drawn by study_charts. Nothing of the study is changed.

    window = CompareWindow(table, thememgr, parent, names=study_db.track_names(path), info=info)     # a separate window; call show()
    window.moment_requested.connect(show_moment)       # (pid, minute_s): the person asked to see this minute (its start, seconds since 1970 UTC) in the video
    window.set_table(table, names=..., info=...)       # new data (after the study was read again): what was chosen stays where it still exists
    window.mark_out_of_date()                          # a time change was saved or taken back: said at once, and nothing can be taken from the old numbers
    window.show_message(sentence)                      # a line of news in this window ("" hides it), for example why a moment cannot be shown

`table` is a study_model.StudyTable (study_db.load_table). `names` is {column: (name, unit)} as study_db.track_names gives it; without a name the viewer's rule
is applied to the column's own description. `info` (study_scan.scan_study) is needed for "Save as CSV...": it says which folders nothing may be saved in.
`background=False` works the overview out at once instead of on a worker thread (for tests); `choose_save(parent, start) -> path or ""` replaces the save
dialog and `ask_replace(parent, files) -> bool` the question whether files that are there already may be replaced. `working` is True while an overview is on
its way.

Tabs: "Overview" (a coloured square of the chosen values), "Two values" (each participant on its own, or all together), "Over time" (one participant),
"Table" (the minutes behind the pair, to copy or save). One row of filters above the tabs applies to all of them; the picture over time shows every minute at
its own time, so the delay of the second value does not move it.

REMEMBERED for the next time (`ui_memory`, a ui_memory.UiMemory; nothing without one, or without a settings file): the window's size, place and maximised
state, the tab, the first and the second value, the ticked values of the overview and its folded groups, "Each participant" or "All together", the highlighted
participant and the one shown over time, the kind of table on the "Table" tab, how that table is sorted and its column widths, and where "Save as CSV..." saved
last. The filters above the tabs (participants, walk minutes only, warm-up, delay) are NOT kept: they decide which minutes the numbers come from, so every new
window starts with their defaults. The choices of the last time are given to the first table that can be compared; ticks of measurements that a table has none
of are kept for a later one.

KEYS. Tab moves between the controls, the arrow keys move inside a picture, Enter or Space picks there, Escape closes the bar "Show this moment". Every key
pressed here stays here: it never moves a video or makes a mark in an open viewer.
"""
from __future__ import annotations

import dataclasses
import functools
import html
import os
import re
import threading
from collections import Counter
from typing import NamedTuple

from PySide6.QtCore import QAbstractTableModel, QEvent, QMimeData, QModelIndex, QObject, QRect, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QPalette, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QMenu, QPushButton,
                               QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QTabBar, QTableView, QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from gazewake import urbanheat

from . import icons, screens, study_exportui, study_jobs, study_stats, theme
from .study_charts import LinesView, MatrixView, Panel, ScatterGrid, TogetherScatter, Variable, lag_words, minutes_words, no_number_words, number_text, rho_text
from .study_model import SOURCE_NAMES, Column, StudyError, StudyTable
from .study_timeline import LocalClock, day_text
from .ui_memory import UiMemory, keep_columns, keep_window

__all__ = ["CompareWindow", "PairModel", "PairRow", "screen_variables", "summary_texts", "pair_rows", "pair_export_table", "CAVEAT", "EXPLANATION",
           "OUT_OF_DATE", "NOT_REPLACED", "SHARED_NOTE", "MIN_SIZE", "SMALLEST", "MAX_VALUES", "OVERVIEW", "TWO_VALUES", "OVER_TIME", "TABLE"]

CAVEAT = ("These numbers describe how values moved together in these walks. Minutes next to each other are alike, and moving together does not show that one "
          "thing causes another.")
EXPLANATION = ("A rank correlation runs from +1 (when one value was higher, the other was higher too) through 0 (no steady pattern) to -1 (one higher, the "
               "other lower); the median is the middle one of the people's numbers.")
OUT_OF_DATE = ("[!] Out of date: a time change was saved or taken back after these numbers were worked out. Press \"Compare values...\" in the study window to "
               "work them out again.")
NOT_REPLACED = ("Nothing was saved, so no file was replaced. To save these minutes, press \"Save as CSV...\" again and choose another name.")
NOBODY = "Nobody is chosen. Choose at least one participant above."
TOO_FEW_VALUES = "Choose at least two values in the list on the left."
SAME_VALUE = "Choose two different values."
NO_ROWS = "The table holds no minutes, so there is nothing to compare."
NO_VALUES = "No measurement has values in this table, so there is nothing to compare."
WORKING = "Working out the numbers..."
NO_PAIRS = "No minute has both values."
TOGETHER_NOTE = ("Every minute of everyone in one picture, so its shape also shows how people differ from each other. The number above is worked out person "
                 "by person, never from this whole cloud of dots.")
SHARED_NOTE = "People who walked on the same day have the same air sensor and weather values, so for these, their agreement says less than it seems."
_SHARED_PREFIXES = ("atmo_", "ref_")                   # the air sensor's file belongs to a day, the weather station to everyone
MAX_VALUES = 20                                        # in the overview
DEFAULT_SIZE = (1200, 760)
MIN_SIZE = (870, 560)                                  # the window's content is never drawn smaller than this (870: a window of 890 with a
SMALLEST = (640, 360)                                  # scroll bar) ... but the window may be, on a small screen: the rest is reached by scrolling
DEBOUNCE_MS = 150                                      # the numbers are worked out this long after the last change of the filters
CACHE_SIZE = 12                                        # overviews that are kept
MAX_KEPT = 200                                         # at most this many ticks of measurements that a table has none of are remembered
KINDS = ("excel", "standard")                          # of the table on the "Table" tab
OVERVIEW, TWO_VALUES, OVER_TIME, TABLE = range(4)
_TAB_NAMES = ("Overview", "Two values", "Over time", "Table")
_GROUPS = (("emp_", "wrist"), ("gps_", "gps"), ("atmo_", "air"), ("ref_", "weather"), ("neon_", "eye"))     # the order of the lists
_OTHER = "Other"
_FIRST_PAIR = ("gps_speed_ms", "emp_hr_clean")
_RUNNING: list = []                                    # (worker, its messenger), kept until the window's thread sees that the worker has ended


# ------------------------------------------------------------------------------------------------------------------ words and tables (no widgets)
def _device_of(column: str) -> tuple:
    """(place in the lists, device name) of a column."""
    for place, (prefix, source) in enumerate(_GROUPS):
        if column.startswith(prefix):
            return place, SOURCE_NAMES[source]
    return len(_GROUPS), _OTHER


def screen_variables(table: StudyTable, names: dict | None = None) -> list:
    """[Variable] of the measurements that can be compared, in the order of the lists (by device, then as in the table). The names are those the viewer gives
    its lines: from `names` ({column: (name, unit)}), else by the viewer's rule from the column's description. Two equal names are told apart by the device."""
    columns = study_stats.variables(table)
    fallback = urbanheat.make_labels([c.name for c in columns], {c.name: c.description for c in columns})
    found: list = []
    for c in columns:
        label, unit = (names or {}).get(c.name) or (fallback[c.name], c.unit)
        found.append(Variable(c.name, label or fallback[c.name], unit or c.unit, c.description))
    for more in (lambda v: _device_of(v.column)[1], lambda v: v.column):
        times = Counter(v.label.casefold() for v in found)
        found = [dataclasses.replace(v, label=f"{v.label} ({more(v)})") if times[v.label.casefold()] > 1 else v for v in found]
    return sorted(found, key=lambda v: _device_of(v.column)[0])


def summary_texts(summary: study_stats.PairSummary) -> tuple:
    """(the line about everyone, the line about who is not counted or "") for two values."""
    found = summary.per_person
    longest = max((n for _, n in found.values()), default=0)
    if not summary.people:
        if not longest:
            head = NO_PAIRS
        elif longest >= study_stats.MIN_MINUTES:
            head = "No number: one of the two values never changed in these minutes."
        else:
            head = f"Too few minutes: a number needs at least {study_stats.MIN_MINUTES} minutes with both values for one person."
    elif summary.people == 1:
        head = f"Only 1 person can be counted: {rho_text(summary.median)}"
    else:
        side = ("no common direction" if rho_text(summary.median) == "0.00" else                  # a number that reads as 0 points neither way
                f"{summary.same_direction} of {summary.people} in the same direction")
        head = f"Median over {summary.people} people: {rho_text(summary.median)}; {side}"
    left = [(pid, no_number_words(n)) for pid, (rho, n) in found.items() if rho is None]
    if not left or (not summary.people and len({why for _, why in left}) < 2):
        return head, ""                                                    # nothing more to say than the line above
    if len(left) <= 6:
        listed = ", ".join(f"{pid} ({why})" for pid, why in left)
    else:
        why_counts = Counter(why for _, why in left)
        listed = f"{len(left)} of {len(found)} people (" + ", ".join(f"{why}: {n}" for why, n in why_counts.items()) + ")"
    return head, f"Not counted: {listed}."


class PairRow(NamedTuple):
    pid: str
    minute_s: int                                      # the minute of the first value
    time_local: str | None
    first: float
    second: float
    second_time_local: str | None                      # the time of the minute of the second value (the same without a delay)


def pair_rows(table: StudyTable, a: str, b: str, selection, lag_min: int = 0) -> list:
    """[PairRow]: the minutes behind two values (study_stats.pairs), participant by participant in time order."""
    when: dict = {}
    for row in table.rows:
        when.setdefault((row.get("participant"), study_stats.minute_of(row)), row.get("time_local"))
    return [PairRow(pid, minute, when.get((pid, minute)), x, y, when.get((pid, minute + 60 * lag_min)))
            for pid, found in study_stats.pairs(table, a, b, selection, lag_min).items() for minute, x, y in found]


def pair_export_table(table: StudyTable, rows: list, a: str, b: str, selection, lag_min: int = 0) -> StudyTable:
    """The rows of the "Table" tab as a table that study_export can write: participant, time_local, the two columns under their own names and, with a delay,
    time_local_second (the time that the second value belongs to). Its notes say what was chosen."""
    own = {c.name: c for c in table.columns}
    columns = [own.get("participant", Column("participant", "text", "", "Participant number")),
               own.get("time_local", Column("time_local", "text", "local", "Local time of the minute")), own[a], own[b]]
    if lag_min:
        columns.append(Column("time_local_second", "text", "local", "Local time of the minute that the second value comes from"))
    lines = [{"participant": r.pid, "time_local": r.time_local, a: r.first, b: r.second, "time_local_second": r.second_time_local} for r in rows]
    chosen = selection.participants
    people = [p for p in table.participants if chosen is None or p.pid in chosen]
    notes = [f"Only the minutes that have both {a} and {b}, one row for each such minute and participant."]
    if lag_min:
        notes.append(f"In each row, {b} is the value of the minute {lag_words(lag_min)} than time_local: that time is in the column time_local_second.")
    notes.append("Only the minutes of the walk." if selection.walk_only else "All minutes of the table, also those before and after the walk.")
    if selection.leave_out_warmup:
        notes.append("The values of the air sensor from its warm-up were left out.")
    notes.append("Participants chosen: " + (", ".join(sorted(chosen)) if chosen is not None else "everyone") + ".")
    return StudyTable(columns, lines, people, list(table.corrections), table.weather_station, notes + list(table.notes), table.local_tz, table.pad_min)


def _clipboard_data() -> QMimeData:
    """An empty data object for the clipboard, made by Qt itself: one that Python makes and the clipboard still holds when the program ends makes it crash at
    that moment (seen with PySide6 6.12)."""
    return QTextEdit().createMimeDataFromSelection()          # nothing is selected in a new text field: a plain, empty one


def _screen_time(text) -> str:
    """"2031-03-04T10:07:00+01:00" -> "2031-03-04 10:07"."""
    return str(text)[:16].replace("T", " ") if text else ""


# ------------------------------------------------------------------------------------------------------------------ the table of the minutes
class PairModel(QAbstractTableModel):
    """The rows of the "Table" tab. It sorts numbers as numbers and times as times."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.rows: list = []                           # PairRow in the order shown
        self.headers: list = []
        self.tips: list = []
        self._place: dict = {}                         # participant -> its place in the table
        self._sorted = (0, Qt.SortOrder.AscendingOrder)

    def start_sorted(self, column: int, order) -> None:
        """How rows that are still to come are to be sorted (as the person chose the last time)."""
        self._sorted = (column, order)

    def set_rows(self, rows: list, headers: list, tips: list) -> None:
        self.beginResetModel()
        self.rows, self.headers, self.tips = list(rows), list(headers), list(tips)
        self._place = {pid: i for i, pid in enumerate(dict.fromkeys(r.pid for r in rows))}
        if self.headers and self._sorted[0] >= len(self.headers):          # the column it was sorted by is gone
            self._sorted = (0, Qt.SortOrder.AscendingOrder)
        self._order()
        self.endResetModel()

    @property
    def sorted_by(self) -> tuple:
        """(column, Qt.SortOrder) of the rows."""
        return self._sorted

    def _order(self) -> None:
        """Sort the rows by the chosen column; equal ones stay in the order of participant and time, whichever way round."""
        column, order = self._sorted
        values = (lambda r: self._place[r.pid], lambda r: r.minute_s, lambda r: r.first, lambda r: r.second, lambda r: r.second_time_local or "")[column]
        self.rows.sort(key=lambda r: (self._place[r.pid], r.minute_s))
        self.rows.sort(key=values, reverse=order == Qt.SortOrder.DescendingOrder)

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        if not 0 <= column < len(self.headers):
            return
        self._sorted = (column, order)
        self.layoutAboutToBeChanged.emit()
        before = self.persistentIndexList()
        held = [(self.rows[i.row()], i.column()) for i in before]
        self._order()
        now = {id(r): i for i, r in enumerate(self.rows)}
        self.changePersistentIndexList(before, [self.index(now[id(r)], c) for r, c in held])
        self.layoutChanged.emit()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.headers)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row, column = self.rows[index.row()], index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return row.pid
            if column in (2, 3):
                return number_text(row[column + 1])
            return _screen_time(row.time_local if column == 1 else row.second_time_local)
        if role == Qt.ItemDataRole.TextAlignmentRole and column in (2, 3):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation != Qt.Orientation.Horizontal or not 0 <= section < len(self.headers):
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]
        if role == Qt.ItemDataRole.ToolTipRole:
            return "<qt>" + html.escape(self.tips[section]) + "</qt>"
        return None


# ------------------------------------------------------------------------------------------------------------------ small widgets
class _KeepOpenMenu(QMenu):
    """A menu that stays open while its boxes are ticked (Escape or a click outside closes it)."""

    def mouseReleaseEvent(self, ev) -> None:
        action = self.actionAt(ev.position().toPoint())
        if action is not None and action.isEnabled() and action.isCheckable():
            action.trigger()
            ev.accept()
            return
        super().mouseReleaseEvent(ev)

    def keyPressEvent(self, ev) -> None:
        action = self.activeAction()
        if ev.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter) and action is not None and action.isEnabled() and action.isCheckable():
            action.trigger()
            ev.accept()
            return
        super().keyPressEvent(ev)


class _DelayBox(QSpinBox):
    """The delay of the second value, written "5 minutes later", and "5 minutes earlier" for a number below 0. A number typed with a sign counts with it
    (-5: earlier, +5: later); without one it keeps the word that stands beside it."""

    LONGEST = " minutes earlier"

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setRange(-study_stats.MAX_LAG_MIN, study_stats.MAX_LAG_MIN)
        self.valueChanged.connect(self._words)
        self._words(self.value())

    def _words(self, value: int) -> None:
        self.setSuffix(f" minute{'' if abs(value) == 1 else 's'} {'earlier' if value < 0 else 'later'}")

    def textFromValue(self, value: int) -> str:
        return str(abs(value))

    def valueFromText(self, text: str) -> int:
        found = re.match(r"\s*([+-]?)\s*(\d+)", text)
        if found is None:
            return self.value()
        sign, number = found.group(1), int(found.group(2))
        return -number if sign == "-" or (not sign and text.rstrip().endswith("earlier")) else number

    def _roomy(self, hint: QSize) -> QSize:
        """Wide enough for the longest words, so that nothing moves when they change."""
        fm = self.fontMetrics()
        return QSize(hint.width() + max(0, fm.horizontalAdvance(self.LONGEST) - fm.horizontalAdvance(self.suffix())), hint.height())

    def sizeHint(self) -> QSize:
        return self._roomy(super().sizeHint())

    def minimumSizeHint(self) -> QSize:
        return self._roomy(super().minimumSizeHint())


class _Messenger(QObject):
    """Brings the result of a worker thread to the window's own thread."""
    done = Signal(object, object, str)                 # what was asked for, the result (None after a failure), the sentence about a failure ("")


def _work_out(messenger: _Messenger, key, table, columns: tuple, selection, lag_min: int) -> None:
    found, failure = None, ""
    try:
        found = study_stats.overview(table, columns, selection, lag_min)
    except MemoryError:
        failure = study_jobs.NO_MEMORY
    except Exception as e:                             # noqa: BLE001 - said on screen, not lost on the worker
        failure = f"The numbers could not be worked out because of an unexpected error ({type(e).__name__})."
    try:
        messenger.done.emit(key, found, failure)
    except RuntimeError:                               # the Qt object is gone: nobody waits for this any more
        pass


def _label(text: str = "", role: str = "", wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    if role:
        label.setProperty("role", role)
    return label


def _sentence() -> QLabel:
    label = _label("", "dim", True)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setContentsMargins(40, 20, 40, 20)
    return label


def _row(*parts, spacing: int = theme.SPACING[1]) -> QHBoxLayout:
    """A line of widgets; None is a stretch, a number a gap, (widget, n) a widget that takes n parts of the room."""
    lay = QHBoxLayout()
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    for part in parts:
        if part is None:
            lay.addStretch(1)
        elif isinstance(part, int):
            lay.addSpacing(part)
        elif isinstance(part, tuple):
            lay.addWidget(*part)
        else:
            lay.addWidget(part)
    return lay


def _page(*parts) -> QWidget:
    page = QWidget()
    lay = QVBoxLayout(page)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(theme.SPACING[0])
    for part in parts:
        if isinstance(part, tuple):
            lay.addWidget(*part)
        elif isinstance(part, QWidget):
            lay.addWidget(part)
        else:
            lay.addLayout(part)
    return page


# ------------------------------------------------------------------------------------------------------------------ the window
class _Sheet(QWidget):
    """What the window scrolls over: `body` in the size of the window, and never smaller than MIN_SIZE. (A scroll area given the body itself would make it as
    tall as its wrapped sentences and pictures would like to be, and scroll where the pictures can simply be a little smaller.)"""

    def __init__(self, body: QWidget):
        super().__init__()
        self.body = body
        body.setParent(self)
        self.setMinimumSize(*MIN_SIZE)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self.body.setGeometry(self.rect())


class CompareWindow(QWidget):
    """See the module's own text."""

    moment_requested = Signal(str, object)             # participant, start of the minute (whole seconds since 1970 UTC)

    def __init__(self, table: StudyTable, thememgr, parent: QWidget | None = None, *, names: dict | None = None, info=None, background: bool = True,
                 choose_save=None, ui_memory=None, ask_replace=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.ui_memory = ui_memory if ui_memory is not None else getattr(parent, "ui_memory", None) or UiMemory()
        self.window_keeper = self.column_keeper = None  # what keeps the window's place and the table's column widths (None without a settings file)
        self._restoring = False                        # the choices of the last time are being set: not choices that are made now
        self._restored = False                         # a table has been given what was chosen the last time
        self._closed_groups = {g for g in self.ui_memory.get_data("compare/closed_groups", [], list) if isinstance(g, str)}
        self.thememgr, self._background = thememgr, background
        self._choose_save = choose_save if choose_save is not None else study_exportui.choose_save
        self._ask_replace = ask_replace if ask_replace is not None else study_exportui.ask_replace
        self.table, self.info = StudyTable(), None
        self.variables: list = []                      # Variable, in the order of the lists
        self.by_column: dict = {}
        self.clock = LocalClock("UTC")
        self.people: list = []                         # participant numbers, in the order of the table
        self._days: dict = {}
        self._left_out: set = set()                    # participants that the person unticked
        self._values: list = []                        # the columns of the overview
        self._problem = ""                             # why the table cannot be compared at all
        self._dirty: set = set()
        self._data = 0                                 # counts the tables: a result of an earlier one is recognised
        self._cache: dict = {}
        self._wanted = None                            # the overview that is to be shown
        self._messenger = None                         # of the worker that runs
        self._next = None                              # what to work out when it has ended
        self._out_of_date = False
        self._moment = None                            # (pid, minute_s) of the bar
        self._own_news = False                         # the line of news is about something this window did with the numbers shown then
        self._filling = False                          # the lists are being filled: their signals mean nothing
        self.setObjectName("CompareWindow")
        self.setWindowIcon(icons.app_icon())
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DEBOUNCE_MS)
        self._timer.timeout.connect(self._refresh)
        self._build()
        self.setMinimumSize(*SMALLEST)
        self._style()
        if thememgr is not None:
            thememgr.changed.connect(self._theme_changed)
        self.fit_to_screen()
        self._keep_arrangement()
        self.set_table(table, names=names, info=info)

    # ------------------------------------------------------------------------------------------------------------------------------ building
    def _build(self) -> None:
        self.body = QWidget()
        outer = QVBoxLayout(self.body)
        outer.setContentsMargins(theme.SPACING[2], theme.SPACING[1], theme.SPACING[2], theme.SPACING[1])
        outer.setSpacing(theme.SPACING[1] - 2)
        self.scroller = QScrollArea()
        self.scroller.setObjectName("CompareScroller")
        self.scroller.setFrameShape(QFrame.Shape.NoFrame)
        self.scroller.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroller.setWidgetResizable(True)
        self.sheet = _Sheet(self.body)
        self.scroller.setWidget(self.sheet)
        for part in (self.scroller.viewport(), self.sheet):
            part.setAutoFillBackground(False)                    # the window's own background shows through
        around = QVBoxLayout(self)
        around.setContentsMargins(0, 0, 0, 0)
        around.addWidget(self.scroller)

        self.banner = _label("", wrap=True)
        self.banner.setObjectName("CompareBanner")
        self.banner.hide()
        outer.addWidget(self.banner)

        self.filters = QWidget()
        self.people_btn = QPushButton("Participants")
        self.people_btn.setToolTip("Whose minutes are looked at")
        self.people_menu = _KeepOpenMenu(self)
        self.people_btn.setMenu(self.people_menu)
        self.walk_box = QCheckBox("Walk minutes only")
        self.walk_box.setChecked(True)
        self.walk_box.setToolTip("Use only the minutes of the walk. Without the tick the few minutes before and after it count too.")
        self.walk_box.toggled.connect(self._filters_changed)
        self.warmup_box = QCheckBox("Leave out air-sensor warm-up")
        self.warmup_box.setToolTip("Do not use the air sensor's values of the first minutes after it was switched on.")
        self.warmup_box.toggled.connect(self._filters_changed)
        self.lag_label = _label("Second value")
        self.lag_box = _DelayBox()
        self.lag_box.setKeyboardTracking(False)
        self.lag_box.setAccessibleName("Second value, minutes later")
        self.lag_box.setToolTip("Compare the first value of a minute with the second value of a later minute. A number below 0 takes an earlier minute.")
        self.lag_box.valueChanged.connect(self._filters_changed)
        self.lag_label.setBuddy(self.lag_box)
        row = _row(self.people_btn, theme.SPACING[1], self.walk_box, theme.SPACING[1], self.warmup_box, None, self.lag_label, self.lag_box)
        self.filters.setLayout(row)
        outer.addWidget(self.filters)

        self.content = QStackedWidget()
        outer.addWidget(self.content, 1)
        self.problem_label = _sentence()
        self.content.addWidget(self.problem_label)

        self.tabs = QTabBar()
        for name in _TAB_NAMES:
            self.tabs.addTab(name)
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.pair_bar = QWidget()
        self.a_box, self.b_box = QComboBox(), QComboBox()
        for box, words in ((self.a_box, "First value"), (self.b_box, "Second value")):
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(18)
            box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            box.setAccessibleName(words)
            box.setMaxVisibleItems(24)
            box.currentIndexChanged.connect(self._pair_changed)
        self.swap_btn = QPushButton("Swap")
        self.swap_btn.setToolTip("Exchange the first and the second value")
        self.swap_btn.clicked.connect(self._swap)
        first, second = _label("First value"), _label("Second value")
        first.setBuddy(self.a_box)
        second.setBuddy(self.b_box)
        self.pair_bar.setLayout(_row(first, (self.a_box, 1), theme.SPACING[1], second, (self.b_box, 1), self.swap_btn))
        self.pages = QStackedWidget()
        for page in (self._build_overview(), self._build_two(), self._build_lines(), self._build_table()):
            self.pages.addWidget(page)
        self.content.addWidget(_page(self.tabs, self.pair_bar, (self.pages, 1)))
        self.tabs.currentChanged.connect(self._tab_changed)
        self.pair_bar.hide()

        self.message = _label("", wrap=True)
        self.message.setObjectName("CompareMessage")
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.message.hide()
        outer.addWidget(self.message)

        self.moment_bar = QFrame()
        self.moment_bar.setObjectName("MomentBar")
        self.moment_label = _label()
        self.moment_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.moment_btn = QPushButton("Show this moment in the video")
        self.moment_btn.setProperty("primary", True)
        self.moment_btn.clicked.connect(self._ask_for_moment)
        self.moment_close = QPushButton("Close")
        self.moment_close.setToolTip("Close this bar (Escape)")
        self.moment_close.clicked.connect(self._hide_moment)
        bar = _row((self.moment_label, 1), self.moment_btn, self.moment_close)
        bar.setContentsMargins(theme.SPACING[1], theme.SPACING[0], theme.SPACING[0], theme.SPACING[0])
        self.moment_bar.setLayout(bar)
        self.moment_bar.hide()
        outer.addWidget(self.moment_bar)

        self.explanation = _label(EXPLANATION, "caption", True)
        outer.addWidget(self.explanation)
        self.caveat = _label(CAVEAT, wrap=True)
        self.caveat.setObjectName("CompareCaveat")
        outer.addWidget(self.caveat)

        order = (self.people_btn, self.walk_box, self.warmup_box, self.lag_box, self.tabs, self.a_box, self.b_box, self.swap_btn, self.chooser,
                 self.usual_btn, self.none_btn, self.matrix.canvas, self.each_btn, self.together_btn, self.highlight_box, self.grid.canvas, self.cloud,
                 self.person_box, self.lines, self.kind_box, self.copy_btn, self.save_btn, self.view, self.moment_btn, self.moment_close)
        for a, b in zip(order, order[1:]):
            QWidget.setTabOrder(a, b)

    def _build_overview(self) -> QWidget:
        self.side = QWidget()
        self.chooser = QTreeWidget()
        self.chooser.setHeaderHidden(True)
        self.chooser.setIndentation(14)
        self.chooser.setAccessibleName("Values in the overview")
        self.chooser.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.chooser.itemChanged.connect(self._value_ticked)
        self.chooser.itemCollapsed.connect(functools.partial(self._group_folded, True))
        self.chooser.itemExpanded.connect(functools.partial(self._group_folded, False))
        self.count_label = _label("", "caption", True)
        self.usual_btn = QPushButton("Usual values")
        self.usual_btn.clicked.connect(self._usual_values)
        self.none_btn = QPushButton("Untick all")
        self.none_btn.clicked.connect(functools.partial(self.set_overview_values, ()))
        for button in (self.usual_btn, self.none_btn):
            button.setProperty("compact", True)
        self.how_label = _label("", "caption", True)
        side = QVBoxLayout(self.side)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(theme.SPACING[0])
        side.addWidget(self.count_label)
        side.addWidget(self.chooser, 1)
        side.addLayout(_row(self.usual_btn, self.none_btn, spacing=theme.SPACING[0]))
        side.addWidget(self.how_label)

        self.matrix = MatrixView(self.thememgr)
        self.matrix.cellClicked.connect(self._cell_clicked)
        self.matrix_sentence = _sentence()
        self.matrix_stack = QStackedWidget()
        self.matrix_stack.addWidget(self.matrix_sentence)
        self.matrix_stack.addWidget(self.matrix)
        self.working_label = _label(WORKING, "caption")
        self.working_label.hide()
        page = QWidget()
        lay = _row(self.side, spacing=theme.SPACING[1])
        lay.addWidget(_page((self.matrix_stack, 1), self.working_label), 1)
        page.setLayout(lay)
        return page

    def _build_two(self) -> QWidget:
        self.each_btn = QRadioButton("Each participant")
        self.together_btn = QRadioButton("All together")
        self.each_btn.setChecked(True)
        self.mode = QButtonGroup(self)
        self.mode.addButton(self.each_btn)
        self.mode.addButton(self.together_btn)
        self.together_btn.toggled.connect(self._mode_changed)
        self.summary_label = _label("", wrap=True)
        self.summary_label.setObjectName("CompareSummary")
        self.summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.summary_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.highlight_label = _label("Highlight")
        self.highlight_box = QComboBox()
        self.highlight_box.setAccessibleName("Highlighted participant")
        self.highlight_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.highlight_box.currentIndexChanged.connect(self._highlight_changed)
        self.highlight_label.setBuddy(self.highlight_box)
        self.note_label = _label("", "caption", True)
        self.grid = ScatterGrid(self.thememgr)
        self.grid.pointClicked.connect(self._pair_point_clicked)
        self.cloud = TogetherScatter(self.thememgr)
        self.cloud.pointClicked.connect(self._pair_point_clicked)
        self.two_sentence = _sentence()
        self.two_stack = QStackedWidget()
        for part in (self.two_sentence, self.grid, self.cloud):
            self.two_stack.addWidget(part)
        top = _row(self.each_btn, self.together_btn, theme.SPACING[2], (self.summary_label, 1), self.highlight_label, self.highlight_box)
        return _page(top, self.note_label, (self.two_stack, 1))

    def _build_lines(self) -> QWidget:
        self.person_box = QComboBox()
        self.person_box.setAccessibleName("Participant shown over time")
        self.person_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.person_box.currentIndexChanged.connect(self._person_changed)
        label = _label("Participant")
        label.setBuddy(self.person_box)
        self.lines_note = _label("", "caption", True)
        self.lines_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lines = LinesView(self.thememgr)
        self.lines.minuteClicked.connect(self._line_clicked)
        self.lines_sentence = _sentence()
        self.lines_stack = QStackedWidget()
        self.lines_stack.addWidget(self.lines_sentence)
        self.lines_stack.addWidget(self.lines)
        return _page(_row(label, self.person_box, theme.SPACING[1], (self.lines_note, 1)), (self.lines_stack, 1))

    def _build_table(self) -> QWidget:
        self.table_count = _label()
        self.table_count.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.kind_box = QComboBox()
        self.kind_box.addItem(study_exportui.EXCEL_CHOICE, "excel")
        self.kind_box.addItem(study_exportui.STANDARD_CHOICE, "standard")
        kind = self.ui_memory.get_choice("compare/kind", KINDS)
        self.kind_box.setCurrentIndex(0 if (study_exportui.excel_preferred() if kind is None else kind == "excel") else 1)
        self.kind_box.activated.connect(self._kind_chosen)
        self.kind_box.setAccessibleName("Kind of table for Copy and Save")
        self.kind_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setToolTip("Copy these minutes, to paste them into a spreadsheet or a text")
        self.copy_btn.clicked.connect(self.copy_table)
        self.save_btn = QPushButton("Save as CSV...")
        self.save_btn.clicked.connect(self.save_table)
        self.model = PairModel(self)
        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setAccessibleName("Minutes with both values")
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setTabKeyNavigation(False)
        self.view.setWordWrap(False)
        self.view.verticalHeader().hide()
        self.view.verticalHeader().setDefaultSectionSize(24)
        self.view.horizontalHeader().setHighlightSections(False)
        self.view.horizontalHeader().setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        self.view.setSortingEnabled(True)
        self.view.horizontalHeader().sectionClicked.connect(self._sort_chosen)      # (after the rows are sorted: the person's click)
        self.view.clicked.connect(self._row_picked)
        self.view.activated.connect(self._row_picked)
        self.table_sentence = _sentence()
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(self.table_sentence)
        self.table_stack.addWidget(self.view)
        top = _row((self.table_count, 1), self.kind_box, self.copy_btn, self.save_btn)
        return _page(top, (self.table_stack, 1))

    def _style(self) -> None:
        t = theme.current()
        self.setStyleSheet(
            "QScrollArea#CompareScroller { background: transparent; }"
            f"QTreeWidget, QTableView {{ background: {t.panel}; border: 1px solid {t.border}; border-radius: 6px; gridline-color: {t.grid}; }}"
            f"QTreeWidget:focus, QTableView:focus {{ border: 1px solid {t.accent_text}; }}"
            f"QTreeWidget::item:selected, QTableView::item:selected {{ background: {t.selection}; color: {t.text}; }}"
            f"QRadioButton::indicator {{ width: 12px; height: 12px; border: 1px solid {t.text_dim}; border-radius: 7px; background: {t.panel}; }}"
            f"QRadioButton::indicator:checked {{ border: 1px solid {t.accent_text}; background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, "
            f"fy:0.5, stop:0 {t.accent_text}, stop:0.55 {t.accent_text}, stop:0.68 {t.panel}, stop:1 {t.panel}); }}"
            f"QRadioButton::indicator:focus {{ border: 2px solid {t.text}; }}"
            f"QHeaderView::section {{ background: {t.titlebar}; color: {t.text}; border: 0; border-bottom: 1px solid {t.border}; padding: 3px 20px 3px 6px; "
            "font-weight: 600; }"
            f"QPushButton[compact=\"true\"] {{ padding-left: 6px; padding-right: 6px; }}"
            f"QPushButton[primary=\"true\"]:disabled {{ background: {t.raised}; border-color: {t.border}; color: {t.text_faint}; }}"
            f"QPushButton:focus {{ border: 2px solid {t.text}; }}"
            f"QCheckBox:disabled, QRadioButton:disabled, QLabel:disabled, QComboBox:disabled, QSpinBox:disabled, QTableView:disabled, "
            f"QTreeWidget:disabled {{ color: {t.text_faint}; }}"
            f"QTabBar::tab:focus {{ color: {t.accent_text}; }}"
            f"QLabel#CompareMessage {{ background: {t.raised}; border: 1px solid {t.border_strong}; border-radius: 6px; padding: 4px 10px; }}"
            f"QLabel#CompareBanner {{ background: {theme.mix(t.panel, t.lane_saccade, 0.22)}; border: 2px solid {t.lane_saccade}; border-radius: 6px; "
            "padding: 5px 10px; font-weight: 600; }"
            f"QFrame#MomentBar {{ background: {t.raised}; border: 1px solid {t.accent_text}; border-radius: 6px; }}"
            f"QLabel#CompareSummary {{ font-weight: 600; }}"
            f"QLabel#CompareCaveat {{ color: {t.text_dim}; font-size: {theme.FONT_PX['small']}px; }}")
        boxes = theme.build_palette(t)                       # a tick box is outlined in a shade of the "window" colour: in the dark theme it would
        boxes.setColor(QPalette.ColorRole.Window, QColor(t.text_dim))        # hardly be seen without a lighter one
        boxes.setColor(QPalette.ColorRole.Base, QColor(t.panel))
        for part in (self.walk_box, self.warmup_box, self.chooser):
            part.setPalette(boxes)

    def _theme_changed(self, _name: str) -> None:
        self._style()
        self.update()

    def fit_to_screen(self) -> None:
        """The default size, cut to the usable area of the screen."""
        virtual = screens.parse_screen_spec(os.environ.get("GAZEWAKE_QT_SCREEN", ""))
        if virtual:
            area = virtual[0].available
        else:
            screen = QGuiApplication.primaryScreen()
            if screen is None:
                self.resize(*DEFAULT_SIZE)
                return
            g = screen.availableGeometry()
            area = screens.Rect(g.x(), g.y(), g.width(), g.height())
        r = screens.default_window_rect(DEFAULT_SIZE, area)
        self.setGeometry(QRect(r.x, r.y, r.w, r.h))

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self.side.setFixedWidth(max(196, min(320, 196 + (self.width() - MIN_SIZE[0]) // 4)))

    # ------------------------------------------------------------------------------------------------------------------------------ what is remembered
    def _keep_arrangement(self) -> None:
        """What the person arranged and chose the last time that does not depend on the table: the window's place (fitted to the screens that exist now), the
        table's column widths and sorting, "All together" and the tab. Kept from now on. Called before the window is shown."""
        if not self.ui_memory.stores:
            return
        self.window_keeper = keep_window(self, self.ui_memory, "compare/window")
        self.window_keeper.restore()
        self.column_keeper = keep_columns(self.view.horizontalHeader(), self.ui_memory, "compare/columns", (0, 1, 4))    # the two values stretch
        self._restoring = True
        try:
            kept = self.ui_memory.get_data("compare/sort", kind=list)
            if kept is not None and len(kept) == 2 and all(type(v) is int for v in kept) and 0 <= kept[0] <= 4 and kept[1] in (0, 1):
                order = Qt.SortOrder(kept[1])
                self.model.start_sorted(kept[0], order)
                self.view.horizontalHeader().setSortIndicator(kept[0], order)
            if self.ui_memory.get_bool("compare/together", False):
                self.together_btn.setChecked(True)
            self.tabs.setCurrentIndex(self.ui_memory.get_int("compare/tab", OVERVIEW, OVERVIEW, TABLE))
        finally:
            self._restoring = False

    def _remembered_values(self):
        """The columns that were ticked for the overview the last time, as far as this table has them; None when the usual ones are to be shown."""
        kept = self.ui_memory.get_data("compare/overview", kind=list)
        if kept is None or not all(isinstance(c, str) for c in kept):
            return None
        ticked = set(kept)
        found = [v.column for v in self.variables if v.column in ticked][:MAX_VALUES]
        if ticked and ticked <= study_stats.LEFT_OUT:                         # nothing but values that are not offered (any more): the usual ones
            return None
        return None if len(found) < 2 <= len(ticked) else set(found)          # fewer than two of them are here: the usual ones

    def _remembered_pair(self):
        """(first, second) of the last time when this table has both of them, else None."""
        kept = self.ui_memory.get_data("compare/pair", kind=list)
        if kept is None or len(kept) != 2 or not all(isinstance(c, str) and c in self.by_column for c in kept):
            return None
        return tuple(kept)

    def _restore_people(self) -> None:
        """The highlighted participant and the one shown over time, as the last time, where this table has them."""
        for box, name in ((self.highlight_box, "compare/highlight"), (self.person_box, "compare/person")):
            found = box.findData(self.ui_memory.get_text(name))
            if found >= 0:
                box.setCurrentIndex(found)

    def _keep_values(self) -> None:
        """Keep the ticked values of the overview. Ticks of measurements that this table has none of stay as they were, unless everything was unticked."""
        before = self.ui_memory.get_data("compare/overview", [], list)
        absent = [c for c in before if isinstance(c, str) and c not in self.by_column and c not in study_stats.LEFT_OUT]      # those are never offered
        self.ui_memory.put_data("compare/overview", absent[:MAX_KEPT] + self._values if self._values else [])

    def _group_folded(self, folded: bool, item) -> None:
        if self._filling:                                      # (building the list opens its groups)
            return
        self._closed_groups.add(item.text(0)) if folded else self._closed_groups.discard(item.text(0))
        self.ui_memory.put_data("compare/closed_groups", sorted(self._closed_groups))

    def _kind_chosen(self, index: int) -> None:
        kind = self.kind_box.itemData(index)
        if kind in KINDS:
            self.ui_memory.put("compare/kind", kind)

    def _sort_chosen(self, *_args) -> None:
        column, order = self.model.sorted_by
        self.ui_memory.put_data("compare/sort", [int(column), 0 if order == Qt.SortOrder.AscendingOrder else 1])

    # ------------------------------------------------------------------------------------------------------------------------------ the data
    def set_table(self, table: StudyTable, names: dict | None = None, info=None) -> None:
        """Show this table (study_db.load_table), with the viewer's names (study_db.track_names) and the study it came from. The filters, the chosen values
        and the tab stay where they still fit. Ends the mark "out of date"."""
        keep_pair = self.pair()
        had_values = bool(self.variables)
        self.table, self.info = table, info
        self._data += 1
        self._cache.clear()
        self._next = self._wanted = None
        self.clock = LocalClock(table.local_tz)
        self.variables = screen_variables(table, names)
        self.by_column = {v.column: v for v in self.variables}
        self.people = list(dict.fromkeys(row.get("participant") for row in table.rows if row.get("participant") is not None))
        self._days = {p.pid: p.day for p in table.participants}
        folder = os.path.basename(os.path.normpath(info.root)) if info is not None else ""
        self.setWindowTitle("GazeWake - compare values" + (f" - {folder}" if folder else ""))
        if not table.rows:
            self._problem = NO_ROWS
        elif not self.variables:
            self._problem = NO_VALUES
        elif len(self.variables) == 1:
            self._problem = f"Only one measurement has values ({self.variables[0].label}), so there is nothing to compare it with."
        else:
            self._problem = ""
        self.problem_label.setText(self._problem)
        self.content.setCurrentIndex(0 if self._problem else 1)
        self.explanation.setVisible(not self._problem)

        restore = not self._restored and not self._problem                          # the first table that can be compared
        self._restored = self._restored or restore
        remembered = self._remembered_values() if restore else None
        kept = set(self._values) & set(self.by_column)
        if remembered is not None:
            kept = remembered
        elif not had_values or (self._values and not kept):
            kept = set(self._usual())
        self._values = [v.column for v in self.variables if v.column in kept]       # in the order of the list
        self._filling = True
        try:
            self._fill_people()
            self._fill_chooser()
            first, second = self._first_pair((self._remembered_pair() if restore else None) or keep_pair)
            self._fill_values(self.a_box, first)
            self._fill_values(self.b_box, second)
            if restore:
                self._restore_people()
        finally:
            self._filling = False
        self.model.set_rows([], [], [])
        self.matrix.canvas.forget_marks()
        self.matrix_stack.setCurrentIndex(0)
        self._set_out_of_date(False, "")
        self.show_message("")
        self._hide_moment()
        self._dirty = {OVERVIEW, TWO_VALUES, OVER_TIME, TABLE}
        self._timer.stop()
        self._refresh()

    def _usual(self) -> list:
        """The values that the overview starts with."""
        found = [name for name in study_stats.default_overview(self.table) if name in self.by_column]
        return found if len(found) >= 2 else [v.column for v in self.variables[:len(study_stats.DEFAULT_OVERVIEW)]]

    def _first_pair(self, kept: tuple) -> tuple:
        columns = [v.column for v in self.variables]
        first = next((c for c in (kept[0], _FIRST_PAIR[0], *columns) if c in self.by_column), None)
        second = kept[1] if kept[1] in self.by_column else None
        if second is None:
            second = next((c for c in (_FIRST_PAIR[1], *columns) if c in self.by_column and c != first), None)
        return first, second

    def _who(self, pid: str) -> str:
        day = self._days.get(pid)
        return f"{pid} ({day_text(day)})" if day else pid

    def _fill_people(self) -> None:
        self.people_menu.clear()
        self.everyone_action = self.people_menu.addAction("Choose all")
        self.everyone_action.triggered.connect(functools.partial(self._choose_everyone, True))
        self.nobody_action = self.people_menu.addAction("Choose none")
        self.nobody_action.triggered.connect(functools.partial(self._choose_everyone, False))
        self.people_menu.addSeparator()
        self.people_actions: dict = {}
        for pid in self.people:
            action = self.people_menu.addAction(self._who(pid))
            action.setCheckable(True)
            action.setChecked(pid not in self._left_out)
            action.toggled.connect(functools.partial(self._person_ticked, pid))
            self.people_actions[pid] = action
        self._people_words()

    def _people_words(self) -> None:
        chosen, n = len(self.chosen_participants()), len(self.people)
        words = "none" if not chosen else f"all {n}" if chosen == n else f"{chosen} of {n}"
        self.people_btn.setText(f"Participants: {words}")
        self._filling, was = True, self._filling
        try:
            for box, nobody in ((self.highlight_box, "nobody"), (self.person_box, None)):
                current = box.currentData()
                box.clear()
                if nobody:
                    box.addItem(nobody, None)
                for pid in self.chosen_participants():
                    box.addItem(pid if nobody else self._who(pid), pid)
                found = box.findData(current) if current is not None else -1
                box.setCurrentIndex(max(0, found))
        finally:
            self._filling = was

    def _fill_chooser(self) -> None:
        self.chooser.clear()
        groups: dict = {}
        for v in self.variables:
            name = _device_of(v.column)[1]
            group = groups.get(name)
            if group is None:
                group = groups[name] = QTreeWidgetItem(self.chooser, [name])
                group.setFlags(Qt.ItemFlag.ItemIsEnabled)
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
            item = QTreeWidgetItem(group, [v.label])
            item.setData(0, Qt.ItemDataRole.UserRole, v.column)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked if v.column in self._values else Qt.CheckState.Unchecked)
            item.setToolTip(0, "<qt>" + "<br>".join(html.escape(line) for line in (v.title, v.description) if line) + "</qt>")
        self.chooser.expandAll()
        for name, group in groups.items():
            if name in self._closed_groups:                    # folded by the person
                group.setExpanded(False)
        self._count_words()

    def value_items(self) -> dict:
        """{column: QTreeWidgetItem} of the list beside the overview."""
        groups = (self.chooser.topLevelItem(i) for i in range(self.chooser.topLevelItemCount()))
        return {g.child(j).data(0, Qt.ItemDataRole.UserRole): g.child(j) for g in groups for j in range(g.childCount())}

    def _fill_values(self, box: QComboBox, current) -> None:
        model = QStandardItemModel(box)
        group = None
        for v in self.variables:
            name = _device_of(v.column)[1]
            if name != group:
                group = name
                head = QStandardItem(name)
                head.setFlags(Qt.ItemFlag.NoItemFlags)
                font = box.font()
                font.setBold(True)
                head.setFont(font)
                model.appendRow(head)
            item = QStandardItem(v.label)
            item.setData(v.column, Qt.ItemDataRole.UserRole)
            item.setToolTip("<qt>" + "<br>".join(html.escape(line) for line in (v.title, v.description) if line) + "</qt>")
            model.appendRow(item)
        box.setModel(model)
        box.setCurrentIndex(box.findData(current) if current is not None else -1)
        longest = max((QFontMetrics(box.font()).horizontalAdvance(v.label) for v in self.variables), default=0)
        box.view().setMinimumWidth(min(460, longest + 48))

    # ------------------------------------------------------------------------------------------------------------------------------ what is chosen
    def chosen_participants(self) -> list:
        return [pid for pid in self.people if pid not in self._left_out]

    def shared_values(self) -> frozenset:
        """The columns whose values several of the chosen people have in common: those of the air sensor and of the weather station, when two of them walked on
        one day."""
        days = [self._days[pid] for pid in self.chosen_participants() if pid in self._days]
        if len(set(days)) == len(days):
            return frozenset()
        return frozenset(column for column in self.by_column if column.startswith(_SHARED_PREFIXES))

    def set_participants(self, pids) -> None:
        """Tick exactly these participants."""
        wanted = set(pids)
        self._left_out = {pid for pid in self._left_out if pid not in self.people} | {pid for pid in self.people if pid not in wanted}
        for pid, action in self.people_actions.items():
            action.blockSignals(True)
            action.setChecked(pid in wanted)
            action.blockSignals(False)
        self._people_words()
        self._filters_changed()

    def _choose_everyone(self, everyone: bool, *_args) -> None:
        self.set_participants(self.people if everyone else ())

    def _person_ticked(self, pid: str, ticked: bool) -> None:
        self._left_out.discard(pid) if ticked else self._left_out.add(pid)
        self._people_words()
        self._filters_changed()

    def selection(self) -> study_stats.Selection:
        return study_stats.Selection(frozenset(self.chosen_participants()), self.walk_box.isChecked(), self.warmup_box.isChecked())

    def lag_min(self) -> int:
        return self.lag_box.value()

    def pair(self) -> tuple:
        """(first column, second column) of the three tabs about two values."""
        return self.a_box.currentData(), self.b_box.currentData()

    def set_pair(self, a: str, b: str) -> None:
        self._filling = True
        try:
            for box, column in ((self.a_box, a), (self.b_box, b)):
                box.setCurrentIndex(box.findData(column))
        finally:
            self._filling = False
        self._pair_changed()

    def _swap(self) -> None:
        a, b = self.pair()
        self.set_pair(b, a)

    def overview_values(self) -> list:
        return list(self._values)

    def set_overview_values(self, columns, *_args) -> None:
        """Tick exactly these values for the overview (at most 20)."""
        wanted = set(list(columns)[:MAX_VALUES])
        self._values = [v.column for v in self.variables if v.column in wanted]
        self.chooser.blockSignals(True)
        for column, item in self.value_items().items():
            item.setCheckState(0, Qt.CheckState.Checked if column in wanted else Qt.CheckState.Unchecked)
        self.chooser.blockSignals(False)
        self._count_words()
        self._overview_changed()

    def _usual_values(self) -> None:
        self.set_overview_values(self._usual())
        self.ui_memory.forget("compare/overview")             # not a choice of its own: every table has its usual values

    def _count_words(self, too_many: bool = False) -> None:
        words = f"Ticked: {len(self._values)} (at least 2, at most {MAX_VALUES})"
        self.count_label.setText(f"At most {MAX_VALUES} values can be shown at once: untick one first." if too_many else words)

    def _value_ticked(self, item, _column: int) -> None:
        column = item.data(0, Qt.ItemDataRole.UserRole)
        if column is None or self._filling:                    # (building the list changes its items too)
            return
        ticked = item.checkState(0) == Qt.CheckState.Checked
        if ticked == (column in self._values):
            return
        if ticked and len(self._values) >= MAX_VALUES:
            self.chooser.blockSignals(True)
            item.setCheckState(0, Qt.CheckState.Unchecked)
            self.chooser.blockSignals(False)
            self._count_words(too_many=True)
            return
        wanted = set(self._values) ^ {column}
        self._values = [v.column for v in self.variables if v.column in wanted]
        self._count_words()
        self._overview_changed()

    # ------------------------------------------------------------------------------------------------------------------------------ changes
    def _changed(self, tabs: set) -> None:
        self._dirty |= tabs
        if self._background:
            self._timer.start()
        else:
            self._refresh()

    def _filters_changed(self, *_args) -> None:
        if self._filling:
            return
        self._hide_moment()
        self._forget_own_news()
        self._changed({OVERVIEW, TWO_VALUES, OVER_TIME, TABLE})

    def _overview_changed(self) -> None:
        self._keep_values()
        self._changed({OVERVIEW})

    def _pair_changed(self, *_args) -> None:
        if self._filling:
            return
        a, b = self.pair()
        if a is not None and b is not None:
            self.ui_memory.put_data("compare/pair", [a, b])
        self._hide_moment()
        self._forget_own_news()
        self._dirty |= {TWO_VALUES, OVER_TIME, TABLE}
        self._refresh()

    def _person_changed(self, *_args) -> None:
        if not self._filling:
            self.ui_memory.put("compare/person", self.person_box.currentData() or "")
            self._hide_moment()
            self._dirty.add(OVER_TIME)
            self._refresh()

    def _highlight_changed(self, *_args) -> None:
        if not self._filling:
            self.ui_memory.put("compare/highlight", self.highlight_box.currentData() or "")
            self.cloud.set_highlight(self.highlight_box.currentData())

    def _mode_changed(self, *_args) -> None:
        if not self._restoring:
            self.ui_memory.put("compare/together", self.together_btn.isChecked())
        self._hide_moment()
        self._dirty.add(TWO_VALUES)
        self._refresh()

    def _tab_changed(self, index: int) -> None:
        if not self._restoring:
            self.ui_memory.put("compare/tab", index)
        self.pages.setCurrentIndex(index)
        self.pair_bar.setVisible(index != OVERVIEW)
        self._refresh()

    def show_tab(self, index: int) -> None:
        self.tabs.setCurrentIndex(index)

    @property
    def working(self) -> bool:
        """Is something still on its way to the screen?"""
        return self._timer.isActive() or self._messenger is not None

    def _refresh(self) -> None:
        """Bring the tab that is shown up to date."""
        self._notice_saved_changes()
        tab = self.tabs.currentIndex()
        if self._problem or tab not in self._dirty:
            return
        self._dirty.discard(tab)
        (self._show_overview, self._show_two, self._show_lines, self._show_table)[tab]()

    # ------------------------------------------------------------------------------------------------------------------------------ the overview
    def _say_overview(self, text: str) -> None:
        self.working_label.hide()
        self.matrix_sentence.setText(text)
        self.matrix_stack.setCurrentIndex(0)

    def _show_overview(self) -> None:
        later = f", taken {lag_words(self.lag_min())}" if self.lag_min() else ""
        self.how_label.setText(f"Each cell compares the value of its row with the value of its column{later}. Point at a cell to see how many people it "
                               "rests on; click it to look closer.")
        self._wanted = self._next = None
        if not self.chosen_participants():
            self._say_overview(NOBODY)
            return
        if len(self._values) < 2:
            self._say_overview(TOO_FEW_VALUES)
            return
        key = (self._data, tuple(self._values), self.selection(), self.lag_min())
        self._wanted = key
        if key in self._cache:
            self._put_overview(key)
        elif not self._background:
            self._cache_result(key, study_stats.overview(self.table, key[1], key[2], key[3]))
            self._put_overview(key)
        else:
            if self.matrix_stack.currentIndex() == 1:                     # the old square stays, faded, until the new numbers are there
                self.matrix.set_dimmed(True)
                self.working_label.show()
            else:
                self.matrix_sentence.setText(WORKING)
            if self._messenger is None:
                self._start(key)
            else:
                self._next = key

    def _start(self, key) -> None:
        messenger = _Messenger()
        messenger.done.connect(self._overview_done, Qt.ConnectionType.QueuedConnection)
        self._messenger = messenger
        worker = threading.Thread(target=_work_out, args=(messenger, key, self.table, key[1], key[2], key[3]), name="gazewake-compare", daemon=True)
        _RUNNING[:] = [(old, kept) for old, kept in _RUNNING if old.is_alive()] + [(worker, messenger)]
        worker.start()

    @Slot(object, object, str)
    def _overview_done(self, key, found, failure: str) -> None:
        self._messenger = None
        if found is not None and key[0] == self._data:
            self._cache_result(key, found)
        following, self._next = self._next, None
        if key == self._wanted:
            if found is None:
                self._say_overview(failure)
            else:
                self._put_overview(key)
        elif following is not None and following == self._wanted:
            self._start(following)

    def _cache_result(self, key, found: dict) -> None:
        while len(self._cache) >= CACHE_SIZE:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = found

    def _put_overview(self, key) -> None:
        _data, columns, _selection, lag = key
        self.working_label.hide()
        self.matrix.set_data([self.by_column[c] for c in columns], self._cache[key], lag, self.shared_values())
        self.matrix.set_dimmed(self._out_of_date)
        self.matrix_stack.setCurrentIndex(1)

    def _cell_clicked(self, a: str, b: str) -> None:
        self.set_pair(a, b)
        self.show_tab(TWO_VALUES)
        (self.each_btn if self.each_btn.isChecked() else self.together_btn).setFocus()

    # ------------------------------------------------------------------------------------------------------------------------------ two values
    def _why_no_pair(self) -> str:
        a, b = self.pair()
        if not self.chosen_participants():
            return NOBODY
        return "" if a is not None and b is not None and a != b else SAME_VALUE

    def _show_two(self) -> None:
        together = self.together_btn.isChecked()
        self.highlight_label.setVisible(together)
        self.highlight_box.setVisible(together)
        why = self._why_no_pair()
        if why:
            self.summary_label.setText("")
            self.note_label.setText("")
            self.note_label.hide()
            self.two_sentence.setText(why)
            self.two_stack.setCurrentIndex(0)
            return
        a, b = self.pair()
        selection, lag = self.selection(), self.lag_min()
        summary = study_stats.pair_summary(self.table, a, b, selection, lag)
        found = study_stats.pairs(self.table, a, b, selection, lag)
        head, left = summary_texts(summary)
        self.summary_label.setText(head)
        shared = SHARED_NOTE if self.shared_values().intersection((a, b)) else ""
        notes = [f"The second value is taken {lag_words(lag)}." if lag else "", left, TOGETHER_NOTE if together else "", shared]
        self.note_label.setText(" ".join(n for n in notes if n))
        self.note_label.setVisible(any(notes))
        if not summary.per_person:
            self.two_sentence.setText(NO_PAIRS)
            self.two_stack.setCurrentIndex(0)
        elif together:
            self.cloud.set_data(found, self.by_column[a], self.by_column[b], self.clock, lag)
            self.cloud.set_highlight(self.highlight_box.currentData())
            self.two_stack.setCurrentIndex(2)
        else:
            panels = [Panel(pid, found[pid], rho, n) for pid, (rho, n) in summary.per_person.items()]
            self.grid.set_data(panels, self.by_column[a], self.by_column[b], self.clock, lag)
            self.two_stack.setCurrentIndex(1)

    # ------------------------------------------------------------------------------------------------------------------------------ over time
    def minutes_of(self, pid: str, a: str, b: str) -> list:
        """[(minute_s, first value, second value, in the walk)] of one participant, every minute of the table, in time order."""
        leave = self.warmup_box.isChecked()
        found: dict = {}
        for row in self.table.rows:
            if row.get("participant") == pid:
                minute = study_stats.minute_of(row)
                if minute is not None:
                    found.setdefault(minute, (minute, study_stats.value_of(row, a, leave), study_stats.value_of(row, b, leave), row.get("phase") == "walk"))
        return [found[minute] for minute in sorted(found)]

    def _show_lines(self) -> None:
        why = self._why_no_pair()
        pid = self.person_box.currentData()
        minutes = [] if why else self.minutes_of(pid, *self.pair())
        lag = self.lag_min()
        if why or not minutes:
            self.lines_note.setText("")
            self.lines_sentence.setText(why or "There is no minute to show for this participant.")
            self.lines_stack.setCurrentIndex(0)
            return
        self.lines_note.setText(f"Both values at their own times: the delay of {minutes_words(abs(lag))} does not move this picture." if lag else
                                "Click a minute to see that moment in the video.")
        a, b = (self.by_column[c] for c in self.pair())
        self.lines.set_data(pid, minutes, a, b, self.clock, self.walk_box.isChecked())
        self.lines_stack.setCurrentIndex(1)

    # ------------------------------------------------------------------------------------------------------------------------------ the table
    def _show_table(self) -> None:
        why = self._why_no_pair()
        a, b = self.pair()
        rows = [] if why else pair_rows(self.table, a, b, self.selection(), self.lag_min())
        if not why:
            first, second = self.by_column[a], self.by_column[b]
            headers = ["Participant", "Local time"] + [f"{v.label}\n({v.unit})" if v.unit else v.label for v in (first, second)]
            tips = ["Participant number", "Local time of the minute (of the first value)", first.title, second.title]
            if self.lag_min():
                headers.append("Time of the\nsecond value")
                tips.append(f"The second value is taken {lag_words(self.lag_min())}: this is its time")
            self.model.set_rows(rows, headers, tips)
            self._column_widths()
            self.view.horizontalHeader().setSortIndicator(*self.model.sorted_by)
        else:
            self.model.set_rows([], [], [])
        self.table_count.setText("" if why else f"{minutes_words(len(rows))} with both values")
        self.table_sentence.setText(why or NO_PAIRS)
        self.table_stack.setCurrentIndex(1 if rows else 0)
        self._table_buttons()

    def _column_widths(self) -> None:
        header = self.view.horizontalHeader()
        fm = QFontMetrics(self.view.font())
        for column in range(self.model.columnCount()):
            if column in (2, 3):
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
            else:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
                header.resizeSection(column, max(fm.horizontalAdvance("Participant"), fm.horizontalAdvance("Time of the"),
                                                 fm.horizontalAdvance("2031-03-04 00:00")) + 40)
        if self.column_keeper is not None:
            self.column_keeper.apply()                         # the widths that the person gave them

    def _table_buttons(self) -> None:
        ready = bool(self.model.rows) and not self._out_of_date
        self.copy_btn.setEnabled(ready)
        self.save_btn.setEnabled(ready and self.info is not None)
        self.save_btn.setToolTip("Save these minutes as a CSV file with a file of notes beside it. The files of the study are never changed."
                                 if self.info is not None else "Saving needs the study folder, which this window was not given.")

    def _notice_saved_changes(self) -> None:
        """Mark the window when the saved time changes are no longer those the study was read with. A second GazeWake window can save or take back one at any
        time, so this is asked whenever the window is used again."""
        if self.info is not None and not self._out_of_date and not study_jobs.changes_are_current(self.info):
            self.mark_out_of_date()

    def _still_current(self) -> bool:
        """False, and the window marked, when the numbers shown are old."""
        self._notice_saved_changes()
        return not self._out_of_date

    def _shown_export(self) -> StudyTable:
        a, b = self.pair()
        return pair_export_table(self.table, self.model.rows, a, b, self.selection(), self.lag_min())

    def _table_ready(self) -> bool:
        """The "Table" tab brought up to date with what is chosen now: does it hold rows that may be taken?"""
        if not self._problem and TABLE in self._dirty:
            self._dirty.discard(TABLE)
            self._show_table()
        return bool(self.model.rows) and self._still_current()

    def copy_table(self, *_args) -> bool:
        """Put the minutes of the "Table" tab on the clipboard: as text in the chosen kind of table, and as a table that a spreadsheet pastes into its cells."""
        if not self._table_ready():
            return False
        from . import study_export
        style = self.kind_box.currentData()
        try:
            table = self._shown_export()
            text = study_export._table_bytes(table, style).decode("utf-8-sig")
            decimal = study_export.STYLES[style][1]
            lines = [[html.escape(c.name) for c in table.columns]]
            lines += [[html.escape(study_export._cell(c.kind, row.get(c.name), "\0", decimal)) for c in table.columns] for row in table.rows]
            data = _clipboard_data()
            data.setText(text)
            data.setHtml("<table>" + "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in line) + "</tr>" for line in lines) + "</table>")
            QGuiApplication.clipboard().setMimeData(data)
        except MemoryError:
            self._tell(f"[!] The minutes could not be copied. {study_jobs.NO_MEMORY}")
            return False
        self._tell(f"Copied {minutes_words(len(table.rows))} to the clipboard.")
        return True

    def save_table(self, *_args) -> bool:
        """"Save as CSV...": ask for a name (and whether to replace files that are there already), then write the minutes of the "Table" tab and the notes
        beside them (study_export.export_csv)."""
        if self.info is None or not self._table_ready():
            return False
        data, info, style = self._data, self.info, self.kind_box.currentData()
        table = self._shown_export()
        base = study_jobs.default_export_name(info.root).removesuffix(" per minute.csv")
        folder = self.ui_memory.folder("compare_csv", study_exportui.documents_folder())
        start = os.path.join(folder, f"{base} {table.columns[2].name} and {table.columns[3].name}.csv")
        path = self._choose_save(self, start)
        if not path:
            return False
        self.ui_memory.remember_folder("compare_csv", path)
        replace = study_exportui.agree_to_replace(self, path, info, self._ask_replace)
        if replace is None:
            self._tell(NOT_REPLACED)
            return False
        if data != self._data or not self._still_current():
            self._tell("Nothing was saved, because the numbers changed while the name was chosen. Please press \"Save as CSV...\" again.")
            return False
        from . import study_export
        try:
            saved, notes = study_export.export_csv(table, path, style, info, replace)
        except StudyError as e:
            self._tell(f"[!] The table could not be saved. {e}")
            return False
        except MemoryError:
            self._tell(f"[!] The table could not be saved. {study_jobs.NO_MEMORY}")
            return False
        self._tell(f"The table was saved: {saved}\nThe notes about it were saved beside it: {notes}\nThe files of the study were not changed.")
        return True

    # ------------------------------------------------------------------------------------------------------------------------------ one moment
    def _pair_point_clicked(self, pid: str, minute_s) -> None:
        self._offer_moment(pid, minute_s, self.lag_min())

    def _line_clicked(self, pid: str, minute_s) -> None:
        self._offer_moment(pid, minute_s, 0)

    def _row_picked(self, index) -> None:
        if index.isValid():
            row = self.model.rows[index.row()]
            self._offer_moment(row.pid, row.minute_s, self.lag_min())

    def _offer_moment(self, pid: str, minute_s: int, lag: int) -> None:
        """The bar "P02 at 09:47 - Show this moment in the video"."""
        if not self._still_current():
            return
        self._moment = (pid, int(minute_s))
        text = f"{pid} at {self.clock.hhmm(minute_s)} on {self.clock.full_day(minute_s)}"
        if lag:
            text += f" (the first value; the second is from {self.clock.hhmm(minute_s + 60 * lag)})"
        self.moment_label.setText(text)
        self.moment_label.setToolTip("<qt>" + html.escape(text) + "</qt>")
        self.moment_bar.show()
        self._bring_into_view(self.moment_btn)

    def _bring_into_view(self, part) -> None:
        """In a window too small for everything: scroll to what has just appeared (once the layout has placed it)."""
        QTimer.singleShot(0, self, functools.partial(self.scroller.ensureWidgetVisible, part))

    def moment(self):
        """(participant, minute_s) that the bar offers, None while it is hidden."""
        return self._moment

    def _hide_moment(self, *_args) -> None:
        had_focus = self.moment_btn.hasFocus() or self.moment_close.hasFocus()
        self._moment = None
        self.moment_bar.hide()
        if had_focus:
            self.tabs.setFocus()

    def _ask_for_moment(self) -> None:
        if self._moment is not None and not self._out_of_date:
            self.show_message("")
            self.moment_requested.emit(*self._moment)

    # ------------------------------------------------------------------------------------------------------------------------------ news
    def show_message(self, text: str) -> None:
        """A line of news or the reason why something was not done ("" hides it)."""
        self._own_news = False
        self.message.setText(text)
        self.message.setVisible(bool(text))
        if text:
            self._bring_into_view(self.message)

    def _tell(self, text: str) -> None:
        """News about what was done with the numbers shown now: it goes when they change."""
        self.show_message(text)
        self._own_news = True

    def _forget_own_news(self) -> None:
        if self._own_news:
            self.show_message("")

    @property
    def is_out_of_date(self) -> bool:
        return self._out_of_date

    def mark_out_of_date(self, text: str = "") -> None:
        """The data changed: say it plainly, fade the pictures and take nothing more from them, until `set_table` brings new ones."""
        self._forget_own_news()
        self._set_out_of_date(True, text or OUT_OF_DATE)
        self._hide_moment()

    def _set_out_of_date(self, old: bool, text: str) -> None:
        self._out_of_date = old
        self.banner.setText(text)
        self.banner.setVisible(old)
        for part in (self.pair_bar, self.pages):
            part.setEnabled(not old)
        self.filters.setEnabled(not old and not self._problem)
        for picture in (self.matrix, self.grid, self.cloud, self.lines):
            picture.set_dimmed(old)
        if old:
            self.people_menu.close()
        self._table_buttons()

    # ------------------------------------------------------------------------------------------------------------------------------ keys, closing
    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ShortcutOverride:
            ev.accept()                                          # the keys stay here, never in a shortcut of an open viewer
            return True
        if ev.type() == QEvent.Type.WindowActivate:
            self._notice_saved_changes()                         # the person comes back, perhaps from a window that changed something
        return super().event(ev)

    def keyPressEvent(self, ev) -> None:
        if ev.key() == Qt.Key.Key_Escape and self.moment_bar.isVisible():
            self._hide_moment()
            ev.accept()
            return
        super().keyPressEvent(ev)
