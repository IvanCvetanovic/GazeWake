""""Add data": the dialog in which a person brings new downloads into a study folder. It shows what each file is, where it would go and why, before anything is
copied; the work itself is study_add.py. Downloads are only read, and nothing in the study is changed or replaced. The dialog itself writes nothing.

    dialog = AddDataDialog(folder, info, window, paths)      # info: the study_model.StudyInfo as read, or None (an empty folder that is to become a study)
    dialog.adding.connect(...)                               # just before files are copied: from now on the study folder may change
    dialog.added.connect(...)                                # (report) after a run that added files, see below
    dialog.finished.connect(...)
    dialog.open()                                            # a dialog is used once: make a new one each time

`paths` (files or folders, for example dropped on the study window) are looked at straight away. The look of the program (thememgr) is taken from the parent.

SIGNALS. `adding()` comes just before every copy; nothing else of the dialog writes into the study folder. `added(report)` comes after a copy that added at
least one file (or left files of an item behind that it could not complete): the study_add.Report, whose `participants` holds the (participant, day) pairs to
select (it is empty when only the day's air-sensor file or a weather table was added). A copy that was stopped, by the person or by closing the dialog,
tells it too when files had been added by then (`report.cancelled` is True), and when the dialog is being closed it comes before `finished`. `added(None)`
means that a copy broke off and it is not known what was added. After `added`, of either kind, the folder has to be read again. A copy that adds nothing
gives no `added`.
So at `finished`: `changed_files` True means read the folder again; False means that the study is as it was, whatever `adding` made the window expect.

ALSO FOR THE WINDOW. `add_paths(paths) -> bool` looks at more files (False while files are copied or after the dialog was closed). `busy` is True while
files are looked at, places are checked or files are copied. `changed_files` is True once a copy added files (or broke off), `report` is the last Report.
`shutdown() -> bool` stops all work and waits for it (closing the dialog does that).

DROPS ON THE STUDY WINDOW go through the same two functions as those on the dialog. `accept_as_copy(event)` is for dragEnterEvent, dragMoveEvent and
dropEvent: it takes files as a COPY only, because a drop taken as a "move" lets the program that the files come from delete them. `dropped_paths(mime data)`
gives the texts of the dropped files, folders and web addresses as add_paths takes them; the dialog itself says which of them cannot be used.

WORK. Recognising, planning and copying run on one worker thread at a time. A change of a choice or a tick plans all rows again; a result for earlier
choices is thrown away, and "Add N files" can only be pressed when the places of exactly what is on the screen have arrived. Only what the person picked in a
box is given to study_add.plan as a choice; unticked rows are left out so that they take no place from the others. The list of a box that is open never
changes under the pointer: what a plan brings for it is filled in when it closes.

REMEMBERED the next time (`ui_memory`, taken from the parent; nothing without a settings file): the size of the dialog, the widths of the columns that can be
dragged, and where the two file dialogs were used last. Ticks and choices in the table are decisions about this one copy and are not kept.

Keyboard: Tab and Shift+Tab move, Space ticks the selected row, Enter presses the button that has the focus (it never adds anything by itself), Escape stops
the work that runs and otherwise closes. Keys pressed here never reach the viewer.

For tests: the keyword arguments `settings_for`, `recognise`, `plan` and `copy` replace the functions of study_add, and `choose_files(parent, start) -> list`
and `choose_folder(parent, start) -> path or ""` replace the two file dialogs. `files_folder` and `folder_folder` hold where those dialogs were last used.
"""
from __future__ import annotations

import functools
import html
import os
import threading
import time
import traceback

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, QStandardPaths, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton,
                               QSizePolicy, QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidget, QTableWidgetItem, QTextBrowser,
                               QVBoxLayout, QWidget)

from . import icons, screens, theme
from .study_jobs import NO_MEMORY
from .study_model import DEFAULT_ZONE, StudyError
from .study_timeline import day_text
from .ui_memory import UiMemory, keep_columns, keep_window

__all__ = ["AddDataDialog", "accept_as_copy", "dropped_paths", "carry_over", "when_text", "add_text", "INTRO", "EMPTY_TEXT", "NOTHING_FOUND",
           "STATUS_TEXT", "LEFT_OUT", "ADDED", "COLUMNS", "DEFAULT_SIZE", "MIN_SIZE", "COL_ADD", "COL_WHAT", "COL_FILE", "COL_WHEN", "COL_PERSON", "COL_DAY",
           "COL_STATUS", "LOOK_STOPPED", "STOPPING", "BROKE_OFF"]

DEFAULT_SIZE = (1100, 680)
MIN_SIZE = (840, 390)                                  # inside the room of a 1366 x 768 screen at 150 % scaling (895 x 432); table and details scroll
CLOSE_WAIT_S = 30.0                                    # closing waits at most this long for the files that are looked at ...
COPY_WAIT_S = 180.0                                    # ... and this long for a copy to remove its unfinished file (it stops between two pieces)
PROGRESS_EVERY_S = 0.05                                # a copy reports after every piece of a file; the screen needs far less

INTRO = "The files are copied into the study folder. Your downloads are not changed, and nothing in the study is replaced."
EMPTY_TEXT = ("No files yet.\n\nPress \"Choose files...\" or \"Choose folder...\", or drop the new downloads on this window.\n\nEye-tracker exports (.zip), "
              "GPS tracks (.gpx) and wristband, air-sensor and weather tables (.csv) can be added.")
NOTHING_FOUND = "No files were found in what you chose."
LOOKING_TEXT = "Looking at the files.\n\nLarge files take a while. Nothing is copied until you press the button below."
REFUSED_TEXT = "The files cannot be shown. The reason is written below."
START_LINE = "Choose the new files, or drop them on this window."
LOOKING_LINE = "Looking at the files. Nothing is copied yet."
CHECKING_LINE = "Checking where the files would go..."
COPYING_LINE = "Adding the files. Your downloads are not changed."
LOOK_STOPPED = "Looking at the files was stopped. Nothing was copied."
STOPPING = "Stopping. The file that is being copied is removed again."
BROKE_OFF = "Adding the files broke off, and some of them may have been added."
UNEXPECTED = "An unexpected error stopped it ({kind})."

COLUMNS = ("Add", "What", "File", "When", "Participant", "Day", "Status")
COL_ADD, COL_WHAT, COL_FILE, COL_WHEN, COL_PERSON, COL_DAY, COL_STATUS = range(7)
WIDTHS = (36, 124, 0, 128, 106, 110, 160)              # of the columns; "File" takes what is left
ROW_H = 34

_READY, _NEEDS, _THERE, _BLOCKED, _CANNOT = "ready", "needs a participant", "already there", "blocked", "cannot be added"   # the statuses of study_add
LEFT_OUT, ADDED = "left out", "added"                  # two more that the screen knows
STATUS_TEXT = {_READY: "Ready", _NEEDS: "Needs a participant", _THERE: "Already there", _BLOCKED: "Blocked", _CANNOT: "Cannot be added",
               LEFT_OUT: "Left out", ADDED: "Added"}
_SIGNS = {_READY: "OK", _NEEDS: "?", _THERE: "=", _BLOCKED: "!", _CANNOT: "x", LEFT_OUT: "-", ADDED: "OK"}       # never colour alone
_PERSON_KINDS = ("eye", "gps", "wrist")
_IDLE, _LOOKING, _PLANNING, _COPYING = "idle", "looking", "planning", "copying"
_RUNNING: set = set()                                  # runs whose worker has not ended yet (kept alive on purpose)


# ---------------------------------------------------------------------------------------------------------------------------------- without widgets
def accept_as_copy(ev) -> bool:
    """Take a drag or drop of files as a COPY only: taken as a "move", the program that the files come from might delete them. False, and the event is left
    alone, when it holds no file or address, or can only be moved or linked."""
    if not ev.mimeData().hasUrls() or not ev.possibleActions() & Qt.DropAction.CopyAction:
        ev.ignore()
        return False
    ev.setDropAction(Qt.DropAction.CopyAction)
    ev.accept()
    return True


def dropped_paths(mime) -> list:
    """What was dropped, as texts for AddDataDialog.add_paths: the path of a local file or folder, else the address as it is (it is then refused in plain
    words, as a network path is)."""
    out = []
    for url in mime.urls():
        text = url.toLocalFile() if url.isLocalFile() else url.toString()
        if text:
            out.append(text)
    return out


def _file_key(ref) -> tuple:
    """A file of an item (a path, or a zip and the name in it) in a form that can be compared."""
    if isinstance(ref, tuple):
        return os.path.normcase(ref[0]), ref[1]
    return os.path.normcase(ref), ""


def carry_over(old_items, items, choices: dict, left_out: set, added: set) -> tuple:
    """(choices, left out, added) for a new list of items, after the files were looked at once more: study_add numbers the items anew, and wristband tables
    may have been put together differently. A new item takes over what was said about the earlier items that shared a file with it; a choice only when they
    all agree, "added" only when every one of its files had been added."""
    old = [(item.kind, {_file_key(ref) for ref in item.files}) for item in old_items]
    new_choices, new_left, new_added = {}, set(), set()
    for index, item in enumerate(items):
        keys = {_file_key(ref) for ref in item.files}
        mine = [j for j, (kind, files) in enumerate(old) if kind == item.kind and files & keys]
        picked = {choices[j] for j in mine if j in choices}
        if len(picked) == 1:
            new_choices[index] = picked.pop()
        if any(j in left_out for j in mine):
            new_left.add(index)
        done = set().union(*(old[j][1] for j in mine if j in added))
        if keys and keys <= done:
            new_added.add(index)
    return new_choices, new_left, new_added


def when_text(item, tz: str) -> str:
    """"4 Mar, 10:00-10:14" on the clock of the study; two dates when the file covers more than one day; "-" when no time is known."""
    from . import study_checks as checks                                      # with the readers; loaded when files have been looked at

    def short(day) -> str:
        words = day_text(day.isoformat() if hasattr(day, "isoformat") else day)
        head, _, year = words.rpartition(" ")
        return head if year.isdigit() and 2020 <= int(year) <= 2035 else words      # a year that cannot be right is shown

    if item.start_s is None:
        return short(item.date) if item.date else "-"
    start = item.start_s
    end = max(start, item.end_s if item.end_s is not None else start)
    first, last = checks._local_date(start, tz), checks._local_date(max(start, end - 1), tz)
    if first != last:
        return f"{short(first)} to {short(last)}"
    begins, ends = checks.clock_text(start, tz), checks.clock_text(end, tz)
    if ends == "00:00" and end > start:
        ends = "24:00"
    return f"{short(first)}, {begins}-{ends}"


def add_text(n: int) -> str:
    """The words of the button that adds `n` files."""
    return "Add 1 file" if n == 1 else f"Add {n} files" if n else "Add files"


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _size_words(n: int) -> str:
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f} GB"
    if n >= 1 << 20:
        return f"{round(n / (1 << 20))} MB"
    return f"{max(1, round(n / 1024))} KB"


def _tip(lines) -> str:
    """A tool tip that is shown as the plain text it is (file names can hold '<')."""
    return "<qt>" + "<br>".join(html.escape(str(line)) for line in lines if line) + "</qt>"


def _downloads_folder() -> str:
    """Where the file dialogs start before anything was chosen. Only the name is asked for; nothing in it is looked at."""
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation) or os.path.expanduser("~")


def _ask_files(parent: QWidget, start: str) -> list:
    chosen, _used = QFileDialog.getOpenFileNames(parent, "Choose the new files", start, "Study files (*.zip *.gpx *.csv);;All files (*)")
    return list(chosen)


def _ask_folder(parent: QWidget, start: str) -> str:
    return QFileDialog.getExistingDirectory(parent, "Choose the folder with the new files", start)


# ---------------------------------------------------------------------------------------------------------------------------------- the worker
class _Run(QObject):
    """One piece of work, `work(progress, stopped)`, on a worker thread. `stop()` only asks the work to end: its end is always reported (`ended`), with
    `value`, or `cancelled`, or a plain sentence in `error`. So the report of a copy that was stopped is never lost. `after`: earlier runs that must have
    ended before this one begins."""

    progressed = Signal(object, float, str)
    ended = Signal(object)
    _sent_progress = Signal(float, str)                  # worker -> the object's own thread
    _sent_end = Signal()

    def __init__(self, work, after=(), parent: QObject | None = None):
        super().__init__(parent)
        self._work, self._after = work, tuple(after)
        self._stop, self._done = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        self._last = (0.0, None)
        self.value = None
        self.error = ""
        self.error_detail = ""                              # the traceback of an unexpected error, for a log; never shown to the person
        self.began = False                                  # the work was called (a run stopped while it waited never was)
        self.cancelled = False
        self.handled = False
        self._sent_progress.connect(self._relay_progress, Qt.ConnectionType.QueuedConnection)
        self._sent_end.connect(self._relay_end, Qt.ConnectionType.QueuedConnection)

    def start(self) -> None:
        _RUNNING.add(self)
        self._thread = threading.Thread(target=self._run, name="gazewake-add", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def stopped(self) -> bool:
        return self._stop.is_set()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and not self._done.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        """True when the worker has ended; False when `timeout` seconds passed first."""
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()

    # ---- the worker's side
    def _tell(self, fraction: float, text: str = "") -> None:
        now = time.monotonic()
        if text == self._last[1] and now - self._last[0] < PROGRESS_EVERY_S and fraction < 1.0:
            return
        self._last = (now, text)
        try:
            self._sent_progress.emit(float(fraction), str(text))
        except RuntimeError:                                 # the C++ object is already deleted
            self._stop.set()

    def _run(self) -> None:
        from .study_scan import StudyCancelled
        try:
            for other in self._after:
                while not other.wait(0.05):
                    if self.stopped():
                        raise StudyCancelled()
            self.began = True
            self.value = self._work(self._tell, self.stopped)
        except StudyCancelled:
            self.cancelled = True
        except StudyError as e:
            self.error = str(e)
        except MemoryError:
            self.error = NO_MEMORY
        except Exception as e:                               # noqa: BLE001 - said in plain words, never a traceback
            self.error_detail = traceback.format_exc()
            self.error = UNEXPECTED.format(kind=type(e).__name__)
        finally:
            self._done.set()
            try:
                self._sent_end.emit()
            except RuntimeError:
                pass
            _RUNNING.discard(self)

    # ---- the object's own thread
    @Slot(float, str)
    def _relay_progress(self, fraction: float, text: str) -> None:
        self.progressed.emit(self, fraction, text)

    @Slot()
    def _relay_end(self) -> None:
        self.ended.emit(self)


# ---------------------------------------------------------------------------------------------------------------------------------- small widgets
class _Button(QPushButton):
    """A button that Enter presses only while it has the focus itself. No button of the dialog is a "default" one."""

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setAutoDefault(False)

    def keyPressEvent(self, ev) -> None:
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not ev.isAutoRepeat():
                self.click()
            ev.accept()
            return
        super().keyPressEvent(ev)


class _Choice(QComboBox):
    """A box in a cell of the table. The mouse wheel scrolls the table and never changes what was chosen."""

    focused = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(5)
        self.entries: tuple = ()
        self._waiting: tuple | None = None                  # (entries, current) that arrived while the list was open

    def fill(self, entries: list, current) -> None:
        """`entries`: (words, value). Nothing is reported while the box is filled, and a box that already holds the same is left alone. While its list is
        open the box is not touched, so that the person picks what they see; it is filled when the list closes."""
        entries = tuple(entries)
        if self.view().isVisible():
            self._waiting = (entries, current)
            return
        self._waiting = None
        self.blockSignals(True)
        if entries != self.entries:
            self.clear()
            for words, value in entries:
                self.addItem(words, value)
            self.entries = entries
        place = next((i for i, (_words, value) in enumerate(entries) if value == current), 0)
        if self.currentIndex() != place:
            self.setCurrentIndex(place)
        self.blockSignals(False)

    def hidePopup(self) -> None:
        super().hidePopup()
        if self._waiting is not None:
            QTimer.singleShot(0, self, self._fill_waiting)   # after a choice that closed the list has been told (that fills the box anew)

    def _fill_waiting(self) -> None:
        if self._waiting is not None:
            self.fill(list(self._waiting[0]), self._waiting[1])

    def wheelEvent(self, ev) -> None:
        ev.ignore()

    def focusInEvent(self, ev) -> None:
        super().focusInEvent(ev)
        self.focused.emit()


class _TickDelegate(QStyledItemDelegate):
    """The tick of a row, drawn so that an empty box is seen in both themes (the platform draws its frame almost in the colour of a dark panel)."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        state = index.data(Qt.ItemDataRole.CheckStateRole)
        if state is None:
            super().paint(painter, option, index)
            return
        cell = QStyleOptionViewItem(option)
        self.initStyleOption(cell, index)
        style = cell.widget.style() if cell.widget is not None else QApplication.style()
        box = QRectF(style.subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, cell, cell.widget))
        cell.features &= ~QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
        cell.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, cell, painter, cell.widget)      # the background of the row
        t = theme.current()
        ticked = Qt.CheckState(state) == Qt.CheckState.Checked
        free = bool(index.flags() & Qt.ItemFlag.ItemIsUserCheckable)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        frame = (t.accent if ticked else t.text_dim) if free else t.text_faint
        painter.setPen(QPen(QColor(frame), 1.4))
        painter.setBrush(QColor(t.accent if free else t.raised) if ticked else QColor(t.panel))
        box = box.adjusted(0.7, 0.7, -0.7, -0.7)
        painter.drawRoundedRect(box, 3.0, 3.0)
        if ticked:
            painter.setPen(QPen(QColor(t.on_accent if free else t.text_faint), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                Qt.PenJoinStyle.RoundJoin))
            x, y, w, h = box.x(), box.y(), box.width(), box.height()
            painter.drawPolyline([QPointF(x + 0.22 * w, y + 0.52 * h), QPointF(x + 0.43 * w, y + 0.72 * h), QPointF(x + 0.78 * w, y + 0.30 * h)])
        painter.restore()


class _Table(QTableWidget):
    """The list of what was found. Space ticks or unticks the selected row, whichever of its cells is the current one."""

    def keyPressEvent(self, ev) -> None:
        if ev.key() == Qt.Key.Key_Space:
            tick = self.item(self.currentRow(), COL_ADD)
            if tick is not None and tick.data(Qt.ItemDataRole.CheckStateRole) is not None and tick.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                tick.setCheckState(Qt.CheckState.Unchecked if tick.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked)
            ev.accept()
            return
        super().keyPressEvent(ev)


class _PathLabel(QLabel):
    """A path in one line, cut in the middle when it is too long; `text()` stays whole."""

    def paintEvent(self, _ev) -> None:
        painter = QPainter(self)
        shown = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, max(0, self.contentsRect().width()))
        self.style().drawItemText(painter, self.contentsRect(), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.palette(),
                                  self.isEnabled(), shown, self.foregroundRole())
        painter.end()


def _label(text: str = "", role: str | None = None, wrap: bool = True) -> QLabel:
    out = QLabel(text)
    out.setTextFormat(Qt.TextFormat.PlainText)
    out.setWordWrap(wrap)
    if role:
        out.setProperty("role", role)
    return out


def _colour(t: theme.Tokens, status: str) -> str:
    return {_READY: t.lane_fixation, ADDED: t.lane_fixation, _NEEDS: t.lane_saccade, _BLOCKED: t.lane_blink, _CANNOT: t.lane_blink}.get(status, t.text_dim)


def _badge(status: str, t: theme.Tokens) -> QIcon:
    """A small framed mark with the sign of a status, as the study window draws its marks."""
    picture = QPixmap(44, 32)
    picture.setDevicePixelRatio(2.0)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    colour = QColor(_colour(t, status))
    painter.setPen(QPen(colour, 1.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(0.8, 0.8, 20.4, 14.4), 4.0, 4.0)
    font = QFont(painter.font())
    font.setPixelSize(11)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(QRectF(0, 0, 22, 16), int(Qt.AlignmentFlag.AlignCenter), _SIGNS[status])
    painter.end()
    icon = QIcon()
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Selected, QIcon.Mode.Disabled):          # a selected row must not tint the mark
        icon.addPixmap(picture, mode)
    return icon


# ---------------------------------------------------------------------------------------------------------------------------------- the dialog
class AddDataDialog(QDialog):
    """See the module's own text."""

    adding = Signal()
    added = Signal(object)

    def __init__(self, folder, info=None, parent: QWidget | None = None, paths=(), *, thememgr=None, settings_for=None, recognise=None, plan=None, copy=None,
                 choose_files=None, choose_folder=None, ui_memory=None):
        super().__init__(parent)
        self.ui_memory = ui_memory if ui_memory is not None else getattr(parent, "ui_memory", None) or UiMemory()
        self.folder = os.fsdecode(os.fspath(folder))
        self.info = info
        self.thememgr = thememgr if thememgr is not None else getattr(parent, "thememgr", None)
        self._settings_for, self._recognise, self._plan, self._copy = settings_for, recognise, plan, copy
        self._choose_files = choose_files if choose_files is not None else _ask_files
        self._choose_folder = choose_folder if choose_folder is not None else _ask_folder
        self.files_folder = self.ui_memory.folder("add_files")                # where "Choose files..." was last used
        self.folder_folder = self.ui_memory.folder("add_folder")              # ... and "Choose folder..."
        self.report = None
        self.changed_files = False
        self._paths: list = []                              # what the items on the screen were found in
        self._wanted: list = []                             # ... and what is being looked at
        self._items: list = []
        self._rows: list = []                               # study_add.Planned, one for each item: the last plan that arrived
        self._current = False                               # is that plan the one of the choices and ticks on the screen?
        self._choices: dict = {}                            # item index -> (participant or None, day or None): only what the person picked
        self._left_out: set = set()                         # item indexes whose tick was taken away
        self._added: set = set()                            # item indexes that were added by this dialog
        self._boxes: list = []                              # for each row: (participant box or None, day box or None)
        self._tz = getattr(getattr(info, "settings", None), "local_tz", DEFAULT_ZONE)    # the study's zone; later that of the settings that were read
        self._state = _IDLE
        self._run: _Run | None = None
        self._runs: list = []                               # every run whose worker may still work
        self._error = ""
        self._note = ""                                     # news: what was added, or that something was stopped
        self._report_html = ""                              # the summary of the last copy, shown until a row is chosen
        self._looked = False                                # files have been looked at
        self._filling = False                               # the table is being set by the program, not by the person
        self._copy_bytes = 0
        self._details_text = None
        self._closed = False
        self.setObjectName("AddData")
        self.setWindowTitle("GazeWake - add data")
        self.setWindowIcon(icons.app_icon())
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAcceptDrops(True)
        self._build()
        self.setMinimumSize(*MIN_SIZE)
        self._style()
        if self.thememgr is not None:
            self.thememgr.changed.connect(self._theme_changed)
        self._render()
        self._fit_to_screen()
        self._keep_sizes()
        if paths:
            self.add_paths(paths)

    # ------------------------------------------------------------------------------------------------------------------------------ building
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(theme.SPACING[2], theme.SPACING[1], theme.SPACING[2], theme.SPACING[1])
        outer.setSpacing(theme.SPACING[1])
        self.intro = _label(INTRO)
        outer.addWidget(self.intro)

        top = QHBoxLayout()
        top.setSpacing(theme.SPACING[1])
        self.files_btn = _Button("Choose files...")
        self.files_btn.clicked.connect(self.choose_files)
        top.addWidget(self.files_btn)
        self.folder_btn = _Button("Choose folder...")
        self.folder_btn.setToolTip("Look at every file in a folder and the folders inside it")
        self.folder_btn.clicked.connect(self.choose_folder)
        top.addWidget(self.folder_btn)
        self.folder_label = _PathLabel(f"Study folder: {self.folder}")
        self.folder_label.setTextFormat(Qt.TextFormat.PlainText)
        self.folder_label.setProperty("role", "dim")
        self.folder_label.setToolTip(_tip([self.folder]))
        self.folder_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)      # a long path never widens the window
        top.addWidget(self.folder_label, 1)
        outer.addLayout(top)

        self.progress_row = QWidget()
        row = QHBoxLayout(self.progress_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.SPACING[2])
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(220, 10)
        row.addWidget(self.progress)
        self.progress_label = _PathLabel("")
        self.progress_label.setTextFormat(Qt.TextFormat.PlainText)
        self.progress_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.progress_label, 1)
        self.cancel_btn = _Button("Cancel")
        self.cancel_btn.clicked.connect(self.cancel)
        row.addWidget(self.cancel_btn)
        outer.addWidget(self.progress_row)

        self.stack = QStackedWidget()
        self.empty = _label(EMPTY_TEXT, "dim")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setContentsMargins(40, 8, 40, 8)
        self.stack.addWidget(self.empty)
        self.table = _Table(0, len(COLUMNS))
        self.table.setAccessibleName("The files that were found")
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(ROW_H)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        self.table.setTabKeyNavigation(False)                   # Tab leaves the table for the boxes in it (see _set_tab_order)
        self.table.setIconSize(QSize(22, 16))
        self.table.setItemDelegateForColumn(COL_ADD, _TickDelegate(self.table))
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setMinimumSectionSize(36)
        for column, width in enumerate(WIDTHS):
            if width:
                self.table.setColumnWidth(column, width)
            else:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(header.sizeHint().height() + 2 * ROW_H)
        self.table.itemChanged.connect(self._item_changed)
        self.table.currentCellChanged.connect(self._row_changed)
        self.table.cellClicked.connect(self._row_clicked)
        self.stack.addWidget(self.table)
        outer.addWidget(self.stack, 5)

        self.details = QTextBrowser()
        self.details.setOpenLinks(False)
        self.details.setAccessibleName("About the selected row")
        self.details.setTabChangesFocus(True)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.details.setMinimumHeight(78)
        self.details.setAcceptDrops(False)                     # a drop on it is a drop on the dialog
        self.details.viewport().setAcceptDrops(False)
        outer.addWidget(self.details, 2)

        bottom = QHBoxLayout()
        bottom.setSpacing(theme.SPACING[1])
        self.message = _label()
        self.message.setObjectName("AddMessage")
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.message.setMinimumWidth(1)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bottom.addWidget(self.message, 1)
        self.add_btn = _Button(add_text(0))
        self.add_btn.setProperty("primary", True)
        self.add_btn.clicked.connect(self.add)
        bottom.addWidget(self.add_btn, 0, Qt.AlignmentFlag.AlignBottom)
        self.close_btn = _Button("Close")
        self.close_btn.clicked.connect(self.reject)
        bottom.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(bottom)
        self._set_tab_order()

    def _style(self) -> None:
        t = theme.current()
        self.setStyleSheet(
            f"QTableWidget, QTextBrowser {{ background: {t.panel}; border: 1px solid {t.border}; border-radius: 6px; }}"
            f"QTableWidget:focus, QTextBrowser:focus {{ border: 1px solid {t.accent_text}; }}"
            f"QTableWidget::item:selected {{ background: {t.selection}; color: {t.text}; }}"
            f"QHeaderView::section {{ background: {t.titlebar}; color: {t.text}; border: 0; border-bottom: 1px solid {t.border}; padding: 4px 6px; "
            f"font-weight: 600; }}"
            f"QComboBox:disabled {{ color: {t.text_faint}; }}"
            f"QPushButton[primary=\"true\"]:disabled {{ background: {t.raised}; border-color: {t.border}; color: {t.text_faint}; }}"
            f"QPushButton:focus {{ border: 2px solid {t.text}; }}")

    def _theme_changed(self, _name: str) -> None:
        self._style()
        self._details_text = None
        self._fill_rows()
        self._render()

    def _fit_to_screen(self) -> None:
        """The default size, cut to the usable area of the screen (Qt puts a dialog over its parent)."""
        virtual = screens.parse_screen_spec(os.environ.get("GAZEWAKE_QT_SCREEN", ""))
        if virtual:
            area = virtual[0].available
        else:
            screen = self.parentWidget().screen() if self.parentWidget() is not None else QGuiApplication.primaryScreen()
            if screen is None:
                self.resize(*DEFAULT_SIZE)
                return
            g = screen.availableGeometry()
            area = screens.Rect(g.x(), g.y(), g.width(), g.height())
        r = screens.default_window_rect(DEFAULT_SIZE, area)
        self.resize(r.w, r.h)

    def _keep_sizes(self) -> None:
        """The size of the dialog and the widths of the columns that can be dragged: as the person left them, and kept from now on."""
        if not self.ui_memory.stores:
            return
        keep_window(self, self.ui_memory, "dialogs/add", place=False).restore()
        draggable = [column for column, width in enumerate(WIDTHS) if width]          # "File" takes what is left
        keep_columns(self.table.horizontalHeader(), self.ui_memory, "dialogs/add_columns", draggable)

    def _set_tab_order(self) -> None:
        boxes = [box for pair in self._boxes for box in pair if box is not None]
        order = [self.files_btn, self.folder_btn, self.cancel_btn, self.table, *boxes, self.details, self.add_btn, self.close_btn]
        for a, b in zip(order, order[1:]):
            QWidget.setTabOrder(a, b)

    # ------------------------------------------------------------------------------------------------------------------------------ what is chosen
    @property
    def busy(self) -> bool:
        return self._state != _IDLE

    def _target(self):
        return self.info if self.info is not None else self.folder

    def choose_files(self, _checked: bool = False) -> bool:
        """The button "Choose files...". False when nothing is looked at."""
        if self._closed or self._state == _COPYING:
            return False
        chosen = list(self._choose_files(self, self.files_folder or _downloads_folder()) or [])
        if self._closed or not chosen:
            return False
        self.files_folder = os.path.dirname(os.path.abspath(chosen[0]))
        self.ui_memory.remember_folder("add_files", self.files_folder, is_folder=True)
        return self.add_paths(chosen)

    def choose_folder(self, _checked: bool = False) -> bool:
        """The button "Choose folder...". False when nothing is looked at."""
        if self._closed or self._state == _COPYING:
            return False
        chosen = self._choose_folder(self, self.folder_folder or _downloads_folder())
        if self._closed or not chosen:
            return False
        self.folder_folder = os.path.dirname(os.path.abspath(chosen))
        self.ui_memory.remember_folder("add_folder", self.folder_folder, is_folder=True)
        return self.add_paths([chosen])

    def add_paths(self, paths) -> bool:
        """Look at these files and folders too (all that were chosen are looked at together, so that tables of one wristband are one row)."""
        if isinstance(paths, (str, bytes, os.PathLike)):
            paths = [paths]
        new = [text for text in (os.fsdecode(os.fspath(p)) for p in paths) if text.strip()]
        if self._closed or self._state == _COPYING or not new:
            return False
        before = self._wanted if self._state == _LOOKING else self._paths
        self._wanted = list(dict.fromkeys([*before, *new]))
        self._start_look()
        return True

    # ------------------------------------------------------------------------------------------------------------------------------ the work
    def _start(self, state: str, work) -> None:
        """Start a run; a look or a plan under way is given up (its end is then not listened to)."""
        if self._run is not None:
            self._run.stop()
        self._runs = [r for r in self._runs if r.is_running]
        run = _Run(work, after=self._runs, parent=self)
        self._runs.append(run)
        run.progressed.connect(self._run_progress)
        run.ended.connect(self._run_ended)
        self._run, self._state = run, state
        run.start()

    def _start_look(self) -> None:
        from . import study_add
        settings_for = self._settings_for or study_add.settings_for
        recognise = self._recognise or study_add.recognise
        plan = self._plan or study_add.plan
        target, paths = self._target(), list(self._wanted)
        before = (list(self._items), dict(self._choices), set(self._left_out), set(self._added))

        def work(progress, stopped):
            settings = settings_for(target)
            items = recognise(paths, settings, progress=lambda f, s: progress(0.75 * f, s), cancelled=stopped)
            choices, left_out, added = carry_over(before[0], items, *before[1:])
            rows = plan(target, items, dict(choices), progress=lambda f, s: progress(0.75 + 0.25 * f, s), cancelled=stopped, leave_out=left_out | added)
            return settings, items, choices, left_out, added, rows

        self._error = self._note = ""
        self.progress.setValue(0)
        self.progress.setAccessibleName("Looking at the files")
        self.progress_label.setText("Looking for files")
        self.cancel_btn.setToolTip("Stop looking at the files (Escape)")
        self._start(_LOOKING, work)
        self._render()

    def _start_plan(self) -> None:
        """Where would everything go now? Asked after every change of a box or a tick."""
        from . import study_add
        plan = self._plan or study_add.plan
        target, items, choices = self._target(), list(self._items), dict(self._choices)
        left_out = self._left_out | self._added

        def work(progress, stopped):
            return plan(target, items, choices, progress=progress, cancelled=stopped, leave_out=left_out)

        self._current, self._error = False, ""
        self._start(_PLANNING, work)

    def add(self, _checked: bool = False) -> bool:
        """The button "Add N files". False when nothing was started."""
        if not self.can_add():
            return False
        from . import study_add
        copy = self._copy or study_add.copy
        shown = self._rows
        rows = [row for row in self._ticked() if row.status == _READY]
        self._copy_bytes = sum(target.size for row in rows for target in row.new_files)
        self.adding.emit()
        if self._closed or not self.can_add() or self._rows is not shown:   # whoever listens may have closed the dialog, or the list is another one now
            return False
        self._error = self._note = self._report_html = ""
        self.progress.setValue(0)
        self.progress.setAccessibleName("Adding the files")
        self.progress_label.setText("Starting to copy")
        self.cancel_btn.setToolTip("Stop adding (Escape). Files that are complete stay in the study.")
        self._start(_COPYING, lambda progress, stopped: copy(rows, progress=progress, cancelled=stopped))
        self.progress_row.show()                                  # first, so that the focus goes to "Cancel" and not to some box of the table
        self.cancel_btn.setEnabled(True)
        self.cancel_btn.setFocus()
        self._render()
        return True

    def cancel(self, _checked: bool = False) -> bool:
        """The button "Cancel": stop looking at files, or stop adding them. False when there is nothing to stop."""
        run = self._run
        if run is None or run.stopped() or self._state not in (_LOOKING, _COPYING):
            return False
        run.stop()
        if self._state == _COPYING:                               # its report is waited for: files may have been added
            self.progress_label.setText(STOPPING)
        else:
            self._run, self._state = None, _IDLE
            self._wanted = list(self._paths)
            self._note = LOOK_STOPPED
            if self._items and not self._current:                 # a change was being checked when more files were chosen
                self._start_plan()
        self._render()
        return True

    def _run_progress(self, run, fraction: float, text: str) -> None:
        if run is not self._run or run.stopped() or self._closed or self._state not in (_LOOKING, _COPYING):
            return
        fraction = max(0.0, min(1.0, fraction))
        self.progress.setValue(int(round(fraction * 1000)))
        if self._state == _COPYING:
            text = f"{int(fraction * 100)} % of {_size_words(self._copy_bytes)}   {text}"
        if text:
            self.progress_label.setText(text)

    def _run_ended(self, run) -> None:
        if run is not self._run or run.handled or self._closed:
            return
        if self._state == _COPYING:
            self._copy_done(run)
            return
        run.handled = True
        state, self._run, self._state = self._state, None, _IDLE
        if run.cancelled:
            self._render()
        elif state == _LOOKING:
            self._look_done(run)
        else:
            self._plan_done(run)

    def _look_done(self, run) -> None:
        if run.error:
            self._error = run.error
            self._wanted = list(self._paths)
            if self._items and not self._current:
                failed = self._error
                self._start_plan()
                self._error = failed
            self._render()
            return
        settings, items, choices, left_out, added, rows = run.value
        self._tz = settings.local_tz
        self._paths = list(self._wanted)
        self._items, self._choices, self._left_out, self._added = items, choices, left_out, added
        self._rows, self._current, self._looked = rows, True, True
        self._report_html = ""
        had_focus = self.cancel_btn.hasFocus()
        self._build_rows()
        self._select_attention()
        if had_focus:                                              # before "Cancel" is hidden, so that Qt does not move the focus to some box of the table
            self.stack.setCurrentWidget(self.table if self._rows else self.empty)
            self.add_btn.setEnabled(self.can_add())
            (self.add_btn if self.can_add() else self.table if self._rows else self.files_btn).setFocus()
        self._render()

    def _plan_done(self, run) -> None:
        if run.error:
            self._error = run.error
        else:
            self._rows, self._current = run.value, True
            self._fill_rows()
        self._render()

    def _copy_done(self, run) -> None:
        """The end of a copy, however it ended. It is told once, also when the dialog is being closed."""
        if run.handled:
            return
        run.handled = True
        had_focus = self.cancel_btn.hasFocus()
        self._run, self._state = None, _IDLE
        ended = not run.is_running
        report = run.value if ended else None
        tell = True
        if report is not None:
            self.report = report
            self._note = report.summary
            self._added |= {entry.index for entry in report.added}
            self._report_html = self._summary_html(report)
            tell = bool(report.files_added or report.left_behind)    # either way the study folder holds new files
        elif ended and run.cancelled and not run.began:           # stopped before it began: nothing was copied
            self._note = "Stopped. Nothing was added to the study."
            tell = False
        else:                                                     # an error, or it did not end in time: what was added is not known
            self._error = f"{BROKE_OFF} {run.error}".strip()
        if tell:
            self.changed_files = True
            self.added.emit(report)
        if self._closed:
            return
        if had_focus:                                             # before "Cancel" is hidden, so that Qt does not move the focus to some box of the table
            self.close_btn.setFocus()
        self._filling = True
        self.table.setCurrentCell(-1, -1)                         # the summary is shown until a row is chosen
        self.table.clearSelection()
        self._filling = False
        failed = self._error
        self._start_plan()                                        # the study is another one now
        self._error = failed
        self._fill_rows()
        self._render()

    # ------------------------------------------------------------------------------------------------------------------------------ the table
    def _ticked(self) -> list:
        return [row for row in self._rows if row.index not in self._left_out and row.index not in self._added]

    def files_to_add(self) -> int:
        """How many files "Add N files" would copy: those of the ticked rows that are ready."""
        return sum(len(row.new_files) for row in self._ticked() if row.status == _READY)

    def can_add(self) -> bool:
        """Something is ready, no ticked row waits for a participant, and the places shown are those of what is on the screen."""
        return (not self._closed and self._state == _IDLE and self._current and self.files_to_add() > 0
                and not any(row.status == _NEEDS for row in self._ticked()))

    def _tickable(self, row) -> bool:
        """May the person tick or untick this row? Also a row that is blocked only by another row of the list (study_add then still names its files)."""
        return row.index not in self._added and (row.status in (_READY, _NEEDS) or row.status == _BLOCKED and bool(row.files))

    def _shown_status(self, row) -> str:
        if row.index in self._added:
            return ADDED
        if row.index in self._left_out and self._tickable(row):
            return LEFT_OUT
        return row.status

    def _picked(self, row) -> tuple:
        """(participant, day) as the boxes show them: what the person picked, else what the plan says."""
        if row.index in self._choices:
            pid, day = self._choices[row.index]
            return pid, day or row.day
        return row.pid, row.day

    def _build_rows(self) -> None:
        """A new list: one row for each item, with its boxes."""
        self._filling = True
        self.table.setRowCount(0)
        self.table.setRowCount(len(self._rows))
        self._boxes = []
        for number, row in enumerate(self._rows):
            for column in range(len(COLUMNS)):
                self.table.setItem(number, column, QTableWidgetItem())
            usable = not row.item.problem and row.item.kind != "unknown"
            person = day = None
            if usable and row.item.kind in _PERSON_KINDS:
                person = self._box(number, f"Participant of {row.item.name}", self._person_chosen)
                self.table.setCellWidget(number, COL_PERSON, person)
            if usable and row.item.kind != "weather":
                day = self._box(number, f"Day of {row.item.name}", self._day_chosen)
                self.table.setCellWidget(number, COL_DAY, day)
            self._boxes.append((person, day))
        self._filling = False
        self._details_text = None
        self._set_tab_order()
        self._fill_rows()

    def _box(self, number: int, name: str, chosen) -> _Choice:
        box = _Choice()
        box.setAccessibleName(name)
        box.activated.connect(functools.partial(chosen, number))       # only a choice of the person, never one made by the program
        box.focused.connect(functools.partial(self._box_focused, number))
        return box

    def _fill_rows(self) -> None:
        """Bring the words, marks, ticks and boxes of every row in step with the plan. The widgets stay, so the focus stays."""
        if len(self._boxes) != len(self._rows) or self.table.rowCount() != len(self._rows):
            return
        from . import study_add
        tokens = theme.current()
        self._filling = True
        for number, row in enumerate(self._rows):
            item, status = row.item, self._shown_status(row)
            person, day = self._boxes[number]
            pid, date = self._picked(row)
            texts = {COL_WHAT: study_add.KIND_WORDS.get(item.kind, item.kind), COL_FILE: item.name, COL_WHEN: when_text(item, self._tz),
                     COL_PERSON: "" if person else {"air": "all of that day", "weather": "whole study"}.get(item.kind, "-") if not item.problem else "-",
                     COL_DAY: "" if day else "-", COL_STATUS: STATUS_TEXT.get(status, status)}
            tip = _tip(self._tip_lines(row, status))
            for column, text in texts.items():
                cell = self.table.item(number, column)
                cell.setText(text)
                cell.setToolTip(tip)
                faded = status in (_THERE, _CANNOT, LEFT_OUT) and column != COL_STATUS
                cell.setData(Qt.ItemDataRole.ForegroundRole, QColor(tokens.text_dim) if faded else None)
            self.table.item(number, COL_STATUS).setIcon(_badge(status, tokens))
            tick = self.table.item(number, COL_ADD)
            tick.setToolTip(tip)
            tick.setData(Qt.ItemDataRole.AccessibleTextRole, f"Add {item.name}")
            if self._tickable(row):
                tick.setCheckState(Qt.CheckState.Unchecked if row.index in self._left_out else Qt.CheckState.Checked)
            else:
                tick.setData(Qt.ItemDataRole.CheckStateRole, None)
            if person is not None:
                listed = [*row.people, *(p for p in row.new_people if p not in row.people)]
                entries = [("choose...", None), *((p, p) for p in row.people), *((f"new: {p}", p) for p in row.new_people if p not in row.people)]
                if pid and pid not in listed:
                    entries.append((pid, pid))
                person.fill(entries, pid)
                person.setToolTip(tip)
            if day is not None:
                days = list(row.days)
                if date and date not in days:
                    days.append(date)
                entries = [(day_text(d), d) for d in sorted(days)]
                if not date:
                    entries.insert(0, ("choose...", None))
                day.fill(entries, date)
                day.setToolTip(tip)
        self._filling = False
        self._apply_enabled()

    def _apply_enabled(self) -> None:
        """While files are looked at or copied, nothing in the table can be changed."""
        if len(self._boxes) != len(self._rows) or self.table.rowCount() != len(self._rows):
            return
        free = self._state in (_IDLE, _PLANNING) and not self._closed
        was, self._filling = self._filling, True
        for number, row in enumerate(self._rows):
            for box in self._boxes[number]:
                if box is not None:
                    box.setEnabled(free and row.index not in self._added)
            tick = self.table.item(number, COL_ADD)
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if free and self._tickable(row):
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            if tick.flags() != flags:
                tick.setFlags(flags)
        self._filling = was

    def _select_attention(self) -> None:
        """The first row that needs the person is selected, so that the reason can be read at once; without one, the first that has a note."""
        if not self._rows:
            return
        chosen = next((n for n, row in enumerate(self._rows) if row.note), 0)
        for wanted in (_NEEDS, _BLOCKED, _CANNOT):
            found = next((n for n, row in enumerate(self._rows) if self._shown_status(row) == wanted), None)
            if found is not None:
                chosen = found
                break
        self._filling = True
        self.table.setCurrentCell(chosen, COL_FILE)
        self._filling = False
        self.table.scrollToItem(self.table.item(chosen, COL_FILE))

    def _row_changed(self, row: int, _column: int, before: int, _before_column: int) -> None:
        if not self._filling and row != before:
            self._report_html = ""
            self._show_details()

    def _row_clicked(self, _row: int, _column: int) -> None:
        if self._report_html:
            self._report_html = ""
            self._show_details()

    def _box_focused(self, number: int) -> None:
        if self.table.currentRow() != number and not self._filling:
            self.table.setCurrentCell(number, COL_FILE)

    def _item_changed(self, cell) -> None:
        if self._filling or cell.column() != COL_ADD or not 0 <= cell.row() < len(self._rows):
            return
        row = self._rows[cell.row()]
        if self._state not in (_IDLE, _PLANNING) or cell.data(Qt.ItemDataRole.CheckStateRole) is None:
            return
        off = cell.checkState() == Qt.CheckState.Unchecked
        if off == (row.index in self._left_out):
            return
        self._left_out.symmetric_difference_update({row.index})
        self.table.setCurrentCell(cell.row(), self.table.currentColumn() if self.table.currentRow() == cell.row() else COL_FILE)
        self._changed_by_person()

    def _person_chosen(self, number: int, place: int) -> None:
        self._chosen(number, self._boxes[number][0], place, 0)

    def _day_chosen(self, number: int, place: int) -> None:
        self._chosen(number, self._boxes[number][1], place, 1)

    def _chosen(self, number: int, box: _Choice, place: int, part: int) -> None:
        """The person picked a participant (part 0) or a day (part 1). A new day keeps only a participant that the person picked, never a suggested one."""
        if self._filling or self._closed or not 0 <= number < len(self._rows):
            return
        if self._state not in (_IDLE, _PLANNING):                  # files are looked at: the box shows again what holds
            self._fill_rows()
            return
        row = self._rows[number]
        value = box.itemData(place)
        shown = self._picked(row)
        if value == shown[part]:
            return
        if part == 0:
            self._choices[row.index] = (value, shown[1])
        else:
            self._choices[row.index] = (self._choices.get(row.index, (None, None))[0], value)
        self._report_html = ""
        self.table.setCurrentCell(number, COL_FILE)
        self._changed_by_person()

    def _changed_by_person(self) -> None:
        self._note = self._report_html = ""
        self._start_plan()
        self._fill_rows()
        self._render()

    # ------------------------------------------------------------------------------------------------------------------------------ words
    def _where_words(self, row, status: str) -> str:
        if not row.where:
            return ""
        lead = {_THERE: "Already in", ADDED: "It is in", _BLOCKED: "It was meant for", LEFT_OUT: "It would go to", _NEEDS: "It would go to"}
        return f"{lead.get(status, 'Goes to')}: {row.where} (inside the study folder)"

    def _tip_lines(self, row, status: str) -> list:
        reason = row.reason if status not in (ADDED, LEFT_OUT) else ""
        note = row.note if status == _READY else ""
        return [row.item.name, f"{STATUS_TEXT.get(status, status)}. {reason}".strip(), note, self._where_words(row, status)]

    def _row_html(self, row, tokens: theme.Tokens) -> str:
        item, status = row.item, self._shown_status(row)

        def line(text: str) -> str:
            return f"<p style=\"margin:0 0 4px 0\">{text}</p>"

        said = {ADDED: "It was added to the study just now.", LEFT_OUT: "Its tick is taken away, so it will not be added.",
                _READY: "It will be copied when you press the button below."}.get(status, row.reason)
        parts = [line(f"<span style=\"color:{_colour(tokens, status)}; font-weight:700\">[{_SIGNS.get(status, '?')}]</span> "
                      f"<b>{html.escape(STATUS_TEXT.get(status, status))}.</b> {html.escape(said)}")]
        if row.note and status == _READY:
            parts.append(line(f"<b>Note:</b> {html.escape(row.note)}"))
        where = self._where_words(row, status)
        if where:
            parts.append(line(html.escape(where)))
        if row.why and status != ADDED:
            parts.append(line(f"Why: {html.escape(row.why)}"))
        if item.detail and item.detail != said:
            parts.append(line(html.escape(item.detail)))
        names = [os.path.basename(ref[1] if isinstance(ref, tuple) else ref.rstrip("/\\")) or str(ref) for ref in item.files]
        first = item.files[0] if item.files else ""
        source = first[0] if isinstance(first, tuple) else os.path.dirname(first) if "://" not in first else first
        if names:
            listed = ", ".join(names[:12]) + (f" and {len(names) - 12} more" if len(names) > 12 else "")
            parts.append(line(f"{'File' if len(names) == 1 else 'Files'}: {html.escape(listed)}"))
        if source:
            parts.append(line(f"From: {html.escape(source)}"))
        return "".join(parts)

    def _summary_html(self, report) -> str:
        root = self._rows[0].root if self._rows else self.folder
        parts = [f"<p style=\"margin:0 0 6px 0\"><b>{html.escape(report.summary)}</b></p>"]
        for entry in report.added:
            folders = []
            for path in entry.files:
                try:
                    folders.append(os.path.relpath(os.path.dirname(path), root).replace(os.sep, "/"))
                except ValueError:
                    folders.append(os.path.dirname(path))
            parts.append(f"<p style=\"margin:0 0 3px 0\">Added: {html.escape(entry.name)}, in {html.escape(', '.join(dict.fromkeys(folders)))}</p>")
        for entry in report.not_added:
            parts.append(f"<p style=\"margin:0 0 3px 0\"><b>Not added:</b> {html.escape(entry.name)}. {html.escape(entry.reason)}</p>")
        return "".join(parts)

    def _show_details(self) -> None:
        number = self.table.currentRow()
        if self._report_html:
            text = self._report_html
        elif 0 <= number < len(self._rows):
            text = self._row_html(self._rows[number], theme.current())
        else:
            text = "<p style=\"margin:0\">Select a row to see where it goes and why.</p>"
        if text != self._details_text:                             # not set again: the person may have scrolled
            self._details_text = text
            self.details.setHtml(text)

    def _status_line(self) -> str:
        """The line at the bottom."""
        if self._state == _LOOKING:
            return LOOKING_LINE
        if self._state == _COPYING:
            return COPYING_LINE
        if self._error:
            return f"[!] {self._error}"
        if self._state == _PLANNING:
            return f"{self._note} {CHECKING_LINE}".strip()
        if not self._rows:
            return self._note or (NOTHING_FOUND if self._looked else START_LINE)
        ticked = self._ticked()
        waiting = sum(row.status == _NEEDS for row in ticked)
        ask = ""
        if waiting:
            ask = (f"Choose a participant for {_count(waiting, 'row that needs one', 'rows that need one')}, or take "
                   f"{'its tick' if waiting == 1 else 'their ticks'} away.")
        if self._note:
            return f"{self._note} {ask}".strip()
        if ask:
            return ask
        n = self.files_to_add()
        refused = sum(self._shown_status(row) in (_BLOCKED, _CANNOT) for row in self._rows)
        also = f" {_count(refused, 'row', 'rows')} cannot be added: select one to see why." if refused else ""
        if any(row.note for row in ticked if row.status == _READY):
            also += " A saved time change applies to a file here: select its row to read about it."
        if n:
            return f"Nothing is copied until you press \"{add_text(n)}\".{also}"
        return f"There is nothing to add.{also}"

    def _render(self) -> None:
        """Bring what can be pressed and what is said in step with the state."""
        looking, copying = self._state == _LOOKING, self._state == _COPYING
        self.progress_row.setVisible(looking or copying)
        self.cancel_btn.setEnabled((looking or copying) and self._run is not None and not self._run.stopped())
        self.files_btn.setEnabled(not copying and not self._closed)
        self.folder_btn.setEnabled(not copying and not self._closed)
        n = 0 if copying else self.files_to_add()
        self.add_btn.setText(add_text(n))
        self.add_btn.setEnabled(self.can_add())
        self.close_btn.setText("Stop and close" if copying else "Close")
        self.close_btn.setToolTip("Stop adding and close this window. Files that are complete stay in the study." if copying else
                                  "Close this window (Escape)")
        self.stack.setCurrentWidget(self.table if self._rows else self.empty)
        self.details.setVisible(bool(self._rows))
        if looking:
            middle = LOOKING_TEXT
        elif self._error:
            middle = REFUSED_TEXT
        elif self._looked:
            middle = f"{NOTHING_FOUND}\n\n{START_LINE}"
        else:
            middle = EMPTY_TEXT
        self.empty.setText(middle)
        self._apply_enabled()
        self._show_details()
        line = self._status_line()
        self.message.setText(line)
        self.message.setToolTip(_tip([line]))

    # ------------------------------------------------------------------------------------------------------------------------------ dropping files
    def _takes(self, ev) -> bool:
        """Nothing is taken while files are copied; else only as a copy (accept_as_copy)."""
        if self._closed or self._state == _COPYING:
            ev.ignore()
            return False
        return accept_as_copy(ev)

    def dragEnterEvent(self, ev) -> None:
        self._takes(ev)

    def dragMoveEvent(self, ev) -> None:
        self._takes(ev)

    def dropEvent(self, ev) -> None:
        if self._takes(ev):
            self.add_paths(dropped_paths(ev.mimeData()))

    # ------------------------------------------------------------------------------------------------------------------------------ keys and closing
    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ShortcutOverride:
            ev.accept()                                        # the key goes to the widget that has the focus, never to a shortcut of an open viewer
            return True
        return super().event(ev)

    def keyPressEvent(self, ev) -> None:
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            ev.accept()                                        # Enter adds nothing and closes nothing
            return
        if ev.key() == Qt.Key.Key_Escape and self._state in (_LOOKING, _COPYING):
            if not ev.isAutoRepeat():
                self.cancel()                                  # Escape stops the work first; pressed again afterwards, it closes
            ev.accept()
            return
        super().keyPressEvent(ev)

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        if not ev.spontaneous():
            (self.add_btn if self.add_btn.isEnabled() else self.files_btn).setFocus()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        QTimer.singleShot(0, self._keep_row_in_view)           # after the table has its new size

    def _keep_row_in_view(self) -> None:
        cell = self.table.item(self.table.currentRow(), COL_FILE)
        if cell is not None:
            self.table.scrollToItem(cell)

    def shutdown(self, timeout: float | None = None) -> bool:
        """Stop all work and wait for it; a copy removes its unfinished file, and what it added is still told (`added`). True when all workers have ended.
        After this the dialog does no more work."""
        run, copying = self._run, self._state == _COPYING
        self._closed = True
        if copying:
            self.progress_label.setText(STOPPING)
            self.progress_label.repaint()
        for each in self._runs:
            each.stop()
        if timeout is None:
            timeout = COPY_WAIT_S if copying else CLOSE_WAIT_S
        deadline = time.monotonic() + timeout
        ended = [each.wait(max(0.0, deadline - time.monotonic())) for each in self._runs]
        if copying and run is not None:
            self._copy_done(run)
        self._run, self._state = None, _IDLE
        return all(ended)

    def done(self, code: int) -> None:
        self.shutdown()                                        # every way of closing a dialog comes here
        super().done(code)

    def closeEvent(self, ev) -> None:
        self.shutdown()                                        # ... but closing one that was never shown does not
        super().closeEvent(ev)
