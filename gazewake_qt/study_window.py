"""The study window: a study folder opened in the desktop app. A list of every participant with one status mark per data source, and for the selected participant the
data-check timeline (study_timeline.py), the problems in plain words and the button that opens the participant in the viewer. Nothing is written into the study folder.

    window = StudyWindow(thememgr, settings_path="settings.ini", folder="D:/walk-study")     # a separate top-level window; the folder is read on a worker thread
    window.show()

Keys: Ctrl+O opens a study folder, Escape stops the reading, the arrow keys choose a participant and Enter opens it; Tab moves between the list, the buttons, the
timeline (its keys: study_timeline.py) and the list of problems.

THE READING happens on a worker thread (`StudyScanner`, the pattern of loader.py): `cancel()` returns at once and after it nothing is reported any more.

KEYS AND THE VIEWER. The viewer's keys (Space, the arrows, Home, A, 1 to 9, Delete ...) act from every window of the program. The study window keeps every key that
is pressed in it for itself (`StudyWindow.event`), so that typing here never moves a video or makes a mark.

THE VIEWER of a participant is the program's own (`window.Launcher`: a small loading window, then the main window). One at a time: the one opened earlier is closed
first, in the normal way, and when it refuses to close (marks that could not be saved) nothing new is opened. Closing the study window leaves an open viewer alone;
the program ends when its last window is closed, as Qt does it.
"""
from __future__ import annotations

import functools
import gc
import html
import os
import threading
import traceback

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSettings, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QGuiApplication, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton, QSizePolicy, QSplitter, QStackedWidget,
                               QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTextBrowser, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import data, icons, screens, theme
from .study_model import SEVERITIES, SOURCE_NAMES, SOURCES, StudyError
from .study_timeline import StudyTimeline, day_text

__all__ = ["StudyWindow", "StudyScanner", "ParticipantList", "STATUS_SYMBOLS", "STATUS_WORDS", "SEVERITY_SYMBOLS", "SEVERITY_WORDS", "SETTINGS_KEY", "findings_html"]

SETTINGS_KEY = "study/folder"                          # the folder that was read last, in the settings file of the program
DEFAULT_SIZE = (1280, 720)
MIN_SIZE = (890, 430)                                   # everything can be seen at this size; it fits a 1366 x 768 screen, also at 150 % scaling (895 x 432 of room)
STATUS_SYMBOLS = {"ok": "OK", "check": "?", "problem": "!", "missing": "-"}                # never colour alone: every mark has its own sign
STATUS_WORDS = {"ok": "fine", "check": "please check", "problem": "problem", "missing": "not found"}
SEVERITY_SYMBOLS = {"problem": "!", "check": "?", "note": "i"}
SEVERITY_WORDS = {"problem": "Problem", "check": "Please check", "note": "Note"}
SHORT_NAMES = {"eye": "Eye", "gps": "GPS", "wrist": "Wrist", "air": "Air", "weather": "Weather"}
STATUS_ROLE = Qt.ItemDataRole.UserRole + 1             # the status of a cell of the participant list
FIRST_SOURCE_COLUMN = 2
BADGE_W, BADGE_H = 24, 18
LEGEND_FROM_H = 430                                    # the explanation under the timeline is shown when the window, less the line of news, is at least this high
EMPTY_TEXT = ("No study is open.\n\nChoose \"Open study folder...\" and pick the folder that holds the study: it has one folder for each day (named with six digits: "
              "year, month, day), with one folder for each participant (P01, P02, ...) in it.\n\nThe folder is only read. Nothing in it is changed.")
READING_TEXT = "Reading the study folder.\n\nA large study takes a while. Nothing in the folder is changed."
_RUNNING: set = set()                                  # scanners whose worker has not ended yet (kept alive on purpose)


def _status_colour(t: theme.Tokens, status: str) -> str:
    return {"ok": t.lane_fixation, "check": t.lane_saccade, "problem": t.lane_blink, "note": t.series[5]}.get(status, t.text_faint)


def _tip(lines) -> str:
    """A tool tip that is shown as the plain text it is (file names can hold '<')."""
    return "<qt>" + "<br>".join(html.escape(str(line)) for line in lines) + "</qt>"


def _sorted_findings(findings) -> list:
    return sorted(findings, key=lambda f: SEVERITIES.index(f.severity) if f.severity in SEVERITIES else len(SEVERITIES))


def findings_html(participant, info, tokens: theme.Tokens) -> str:
    """The text under the timeline: the participant's findings (severity as a sign and a word), then those about the whole study."""
    def block(findings) -> str:
        out = []
        for f in _sorted_findings(findings):
            colour = _status_colour(tokens, f.severity)
            where = f"<b>{html.escape(SOURCE_NAMES[f.source])}:</b> " if f.source in SOURCE_NAMES else ""
            more = ""
            if f.suggestion_s and f.source in SOURCE_NAMES:
                more = (f"<br><span style=\"color:{tokens.text_dim}\">The striped bar in the timeline shows where the data would be. "
                        "This is a suggestion only: nothing is changed.</span>")
            out.append(f"<p style=\"margin:0 0 7px 0\"><span style=\"color:{colour}; font-weight:700\">[{SEVERITY_SYMBOLS.get(f.severity, '?')}]</span> "
                       f"<b>{SEVERITY_WORDS.get(f.severity, html.escape(str(f.severity)))}.</b> {where}{html.escape(f.text)}{more}</p>")
        return "".join(out)

    parts = []
    if participant is not None:
        parts.append(f"<h4 style=\"margin:2px 0 6px 0\">About {html.escape(participant.pid)}</h4>")
        parts.append(block(participant.findings) if participant.findings else "<p style=\"margin:0 0 7px 0\">No problems were found for this participant.</p>")
    if info is not None:
        parts.append("<h4 style=\"margin:8px 0 6px 0\">About the whole study</h4>")
        parts.append(block(info.findings) if info.findings else "<p style=\"margin:0\">Nothing to report about the study folder.</p>")
    return "".join(parts)


# ---------------------------------------------------------------------------------------------------------------------------------- the reading
def _default_scan(folder, progress=None, cancelled=None):
    from .study_scan import scan_study                       # imported on the worker thread, when a folder is read for the first time
    return scan_study(folder, progress=progress, cancelled=cancelled)


class StudyScanner(QObject):
    """Reads one study folder on a worker thread. `progress(fraction, sentence)`, then `finished(StudyInfo)` or `failed(sentence)`, all in the thread of this object
    (the GUI thread). `cancel()` never waits: after it returns nothing is emitted any more, not even what the worker had already sent; the worker is asked to stop
    (`cancelled()` of the scan function) and a daemon thread that is in the middle of a file is left to end by itself."""

    progress = Signal(float, str)
    finished = Signal(object)
    failed = Signal(str)
    _sent_progress = Signal(float, str)                      # worker -> the object's own thread
    _sent_end = Signal(bool, object)

    def __init__(self, folder, scan=None, parent: QObject | None = None):
        super().__init__(parent)
        self.folder = str(folder)
        self._scan = scan if scan is not None else _default_scan
        self._lock = threading.RLock()
        self._cancel = False
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        self.error_detail = ""                              # the traceback of an unexpected error, for a log; never shown to the person
        self._sent_progress.connect(self._relay_progress, Qt.ConnectionType.QueuedConnection)
        self._sent_end.connect(self._relay_end, Qt.ConnectionType.QueuedConnection)

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("a StudyScanner runs once")
        _RUNNING.add(self)
        self._thread = threading.Thread(target=self._run, name="gazewake-study", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        with self._lock:
            self._cancel = True

    @property
    def is_cancelled(self) -> bool:
        return self._cancel

    @property
    def is_running(self) -> bool:
        return self._thread is not None and not self._done.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        """True when the worker has ended; False when `timeout` seconds passed first."""
        return self._done.wait(timeout)

    # ---- the worker's side
    def _send(self, signal, *args) -> None:
        with self._lock:
            if self._cancel:
                return
            try:
                signal.emit(*args)
            except RuntimeError:                             # the C++ object is already deleted
                self._cancel = True

    def _on_progress(self, fraction: float, text: str = "") -> None:
        self._send(self._sent_progress, float(fraction), str(text))

    def _run(self) -> None:
        try:
            info = self._scan(self.folder, progress=self._on_progress, cancelled=lambda: self._cancel)
            self._send(self._sent_end, True, info)
        except StudyError as e:
            self._send(self._sent_end, False, str(e))
        except MemoryError:
            self._send(self._sent_end, False, "There is not enough free memory on this PC to read this study folder. Close other programs and try again.")
        except Exception as e:                               # noqa: BLE001 - after a cancel this is the scan's way to stop and _send drops it
            self.error_detail = traceback.format_exc()
            self._send(self._sent_end, False, f"The study folder could not be read because of an unexpected error ({type(e).__name__}).")
        finally:
            self._done.set()
            _RUNNING.discard(self)

    # ---- the object's own thread
    @Slot(float, str)
    def _relay_progress(self, fraction: float, text: str) -> None:
        if not self._cancel:
            self.progress.emit(fraction, text)

    @Slot(bool, object)
    def _relay_end(self, good: bool, payload) -> None:
        if self._cancel:
            return
        if good:
            self.finished.emit(payload)
        else:
            self.failed.emit(str(payload))


# ---------------------------------------------------------------------------------------------------------------------------------- the list
class _StatusDelegate(QStyledItemDelegate):
    """Draws the status of a cell as a small framed mark with its sign ("OK", "?", "!", "-"); in the first column the worst status stands before the participant."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        status = index.data(STATUS_ROLE)
        if not status:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        style = opt.widget.style() if opt.widget is not None else QGuiApplication.instance().style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        t = theme.current()
        r = QRectF(option.rect)
        first = index.column() == 0
        box = QRectF(r.x() + 6 if first else r.center().x() - BADGE_W / 2.0, r.center().y() - BADGE_H / 2.0, BADGE_W, BADGE_H)
        colour = _status_colour(t, status)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(colour), 2.0, Qt.PenStyle.DashLine if status == "missing" else Qt.PenStyle.SolidLine))
        painter.setBrush(QColor(theme.mix(t.panel, colour, 0.0 if status == "missing" else 0.26)))
        painter.drawRoundedRect(box, 5, 5)
        font = QFont(opt.font)
        font.setPixelSize(theme.FONT_PX["caption"] if status == "ok" else theme.FONT_PX["body"])
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(t.text))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, STATUS_SYMBOLS.get(status, "?"))
        if first:
            painter.setFont(opt.font)
            painter.drawText(QRectF(box.right() + 8, r.y(), max(0.0, r.right() - box.right() - 8), r.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        s = super().sizeHint(option, index)
        return QSize(s.width(), max(s.height(), 28))


class ParticipantList(QTreeWidget):
    """One row for each participant: the number, the day and one status mark for each source. `openRequested` for a double click or Enter."""

    openRequested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setColumnCount(FIRST_SOURCE_COLUMN + len(SOURCES))
        self.setHeaderLabels(["Participant", "Day"] + [SHORT_NAMES[s] for s in SOURCES])
        for i, source in enumerate(SOURCES):
            self.headerItem().setToolTip(FIRST_SOURCE_COLUMN + i, SOURCE_NAMES[source])
            self.headerItem().setTextAlignment(FIRST_SOURCE_COLUMN + i, Qt.AlignmentFlag.AlignCenter)
        self.setRootIsDecorated(False)
        self.setItemsExpandable(False)
        self.setUniformRowHeights(True)
        self.setAllColumnsShowFocus(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setItemDelegate(_StatusDelegate(self))
        self.setAccessibleName("Participants")
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionsMovable(False)
        header.setMinimumSectionSize(36)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)       # the day takes what is left, so the list has no empty column
        self._widths: list = []
        self.itemDoubleClicked.connect(self._double_clicked)

    def _double_clicked(self, _item, _column: int) -> None:
        self.openRequested.emit()

    def keyPressEvent(self, ev) -> None:
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not ev.isAutoRepeat():
            self.openRequested.emit()
            ev.accept()
            return
        super().keyPressEvent(ev)

    def fill(self, participants) -> None:
        self.clear()
        for index, p in enumerate(participants):
            item = QTreeWidgetItem([p.pid, day_text(p.day)] + [""] * len(SOURCES))
            item.setData(0, Qt.ItemDataRole.UserRole, index)
            overall = p.status
            item.setData(0, STATUS_ROLE, overall)
            item.setData(0, Qt.ItemDataRole.AccessibleTextRole, f"{p.pid}: {STATUS_WORDS.get(overall, overall)}")
            tip = _tip([f"{p.pid}, {day_text(p.day)}: {STATUS_WORDS.get(overall, overall)}"])
            item.setToolTip(0, tip)
            item.setToolTip(1, tip)
            for i, source in enumerate(SOURCES):
                column = FIRST_SOURCE_COLUMN + i
                found = p.sources.get(source)
                status = found.status if found is not None else "missing"
                lines = [f"{SOURCE_NAMES[source]}: {STATUS_WORDS.get(status, status)}"]
                if found is not None and found.detail:
                    lines.append(found.detail)
                lines += [f.text for f in _sorted_findings(p.findings) if f.source == source]
                item.setData(column, STATUS_ROLE, status)
                item.setData(column, Qt.ItemDataRole.AccessibleTextRole, lines[0])
                item.setToolTip(column, _tip(lines))
            self.addTopLevelItem(item)
        self.fit_columns()

    def fit_columns(self) -> None:
        """The columns as wide as their words and marks need (the day column also takes what is left over)."""
        fm = self.fontMetrics()
        rows = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        names = max([fm.horizontalAdvance(r.text(0)) for r in rows] or [0])
        days = max([fm.horizontalAdvance(r.text(1)) for r in rows] or [0])
        self._widths = [max(names + BADGE_W + 28, fm.horizontalAdvance("Participant") + 22), max(days, fm.horizontalAdvance("88 May 8888")) + 18]
        self._widths += [max(BADGE_W + 16, fm.horizontalAdvance(SHORT_NAMES[source]) + 18) for source in SOURCES]
        for column, width in enumerate(self._widths):
            if column != 1:
                self.setColumnWidth(column, width)

    def wanted_width(self) -> int:
        """The width at which no column is cut: the columns, the frame and a scroll bar."""
        return sum(self._widths) + 2 * self.frameWidth() + 16

    def index_of_current(self):
        item = self.currentItem()
        return None if item is None else item.data(0, Qt.ItemDataRole.UserRole)


class _PathLabel(QLabel):
    """A folder path in one line. A path that is too long is cut in the middle, so that the drive and the name of the study stay readable; `text()` stays whole."""

    def shown_text(self) -> str:
        return self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, max(0, self.contentsRect().width()))

    def paintEvent(self, _ev) -> None:
        painter = QPainter(self)
        self.style().drawItemText(painter, self.contentsRect(), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.palette(), self.isEnabled(),
                                  self.shown_text(), self.foregroundRole())
        painter.end()


class _Button(QPushButton):
    """A button that Enter presses too (outside a dialog Qt gives a button the space bar only)."""

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setAutoDefault(True)


# ---------------------------------------------------------------------------------------------------------------------------------- the window
def _default_launcher(*args, **kwargs):
    from .window import Launcher                             # the viewer (and its players) are loaded when the first participant is opened
    return Launcher(*args, **kwargs)


def _ask_for_folder(parent: QWidget, start: str) -> str:
    return QFileDialog.getExistingDirectory(parent, "Open a study folder", start)


class StudyWindow(QWidget):
    """See the module's own text.

    `studyLoaded(StudyInfo)` after a folder was read, `studyFailed(sentence)` when it cannot be used. For tests: `scan(folder, progress=, cancelled=)` replaces
    study_scan.scan_study, `launcher_factory` replaces window.Launcher (the same arguments), `choose_folder(parent, start) -> path or ""` replaces the folder dialog.
    `annotations_dir` is the program's `--annotations-dir` (the folder of the marks and saved time shifts) for the viewers that this window opens."""

    studyLoaded = Signal(object)
    studyFailed = Signal(str)

    def __init__(self, thememgr, settings_path=None, player_kind: str = "auto", folder=None, parent: QWidget | None = None, *, scan=None, launcher_factory=None,
                 choose_folder=None, annotations_dir=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.thememgr, self.settings_path, self.player_kind = thememgr, settings_path, player_kind
        self.annotations_dir = annotations_dir
        self._scan = scan
        self._launcher_factory = launcher_factory if launcher_factory is not None else _default_launcher
        self._choose_folder = choose_folder if choose_folder is not None else _ask_for_folder
        self.settings = QSettings(str(settings_path), QSettings.Format.IniFormat) if settings_path else None
        self.info = None                                    # the StudyInfo that is shown
        self.scanner: StudyScanner | None = None            # the reading that runs now
        self.launcher = None                                # the viewer opened last (kept so that its windows are not collected)
        self._retired: list = []                            # launchers that were closed while they were still loading
        self._serial = 0                                    # counts the viewers: a late report of an earlier one is recognised
        self._opening = False                               # an opening is under way (a viewer that asks before it closes runs the program's events meanwhile)
        self.setObjectName("StudyWindow")
        self.setWindowTitle("GazeWake - study")
        self.setWindowIcon(icons.app_icon())
        self._build()
        self.setMinimumSize(*MIN_SIZE)
        self._style()
        if thememgr is not None:
            thememgr.changed.connect(self._theme_changed)
        self.fit_to_screen()
        start = str(folder) if folder else self.saved_folder()
        if start:
            self.open_folder(start)

    # ------------------------------------------------------------------------------------------------------------------------------ building
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(theme.SPACING[2], theme.SPACING[2], theme.SPACING[2], theme.SPACING[2])
        outer.setSpacing(theme.SPACING[1])

        top = QHBoxLayout()
        top.setSpacing(theme.SPACING[2])
        self.open_btn = _Button("Open study folder...")
        self.open_btn.setProperty("primary", True)
        self.open_btn.setToolTip("Choose the folder of a study (Ctrl+O). It is only read.")
        self.open_btn.clicked.connect(self.open_dialog)
        top.addWidget(self.open_btn)
        self.folder_label = _PathLabel("")
        self.folder_label.setProperty("role", "dim")
        self.folder_label.setTextFormat(Qt.TextFormat.PlainText)
        self.folder_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)      # a long path never widens the window
        top.addWidget(self.folder_label, 1)
        outer.addLayout(top)

        self.scan_row = QWidget()
        row = QHBoxLayout(self.scan_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.SPACING[2])
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(220, 10)
        self.progress.setAccessibleName("Reading the study folder")
        row.addWidget(self.progress)
        self.progress_label = QLabel("")
        self.progress_label.setTextFormat(Qt.TextFormat.PlainText)
        self.progress_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.progress_label, 1)
        self.cancel_btn = _Button("Cancel")
        self.cancel_btn.setToolTip("Stop reading the folder (Escape)")
        self.cancel_btn.clicked.connect(self.cancel_scan)
        row.addWidget(self.cancel_btn)
        self.scan_row.hide()
        outer.addWidget(self.scan_row)

        self.message = QLabel("")
        self.message.setObjectName("StudyMessage")
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.message.hide()
        outer.addWidget(self.message)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.empty = QLabel(EMPTY_TEXT)
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setProperty("role", "dim")
        self.empty.setContentsMargins(60, 20, 60, 20)
        self.stack.addWidget(self.empty)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.stack.addWidget(self.splitter)
        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(theme.SPACING[0])
        self.list = ParticipantList()
        self.list.currentItemChanged.connect(self._selection_changed)
        self.list.openRequested.connect(self.open_participant)
        left_lay.addWidget(self.list, 1)
        self.list_legend = QLabel("   ".join(f"{STATUS_SYMBOLS[s]} = {STATUS_WORDS[s]}" for s in ("ok", "check", "problem", "missing")))
        self.list_legend.setProperty("role", "caption")
        self.list_legend.setWordWrap(True)
        left_lay.addWidget(self.list_legend)
        left.setMinimumWidth(300)
        self.splitter.addWidget(left)

        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(theme.SPACING[0], 0, 0, 0)
        right_lay.setSpacing(theme.SPACING[1])
        head = QHBoxLayout()
        self.title = QLabel("")
        self.title.setProperty("role", "title")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        head.addWidget(self.title, 1)
        self.participant_btn = _Button("Open participant")
        self.participant_btn.setProperty("primary", True)
        self.participant_btn.clicked.connect(self.open_participant)
        head.addWidget(self.participant_btn)
        right_lay.addLayout(head)
        views = QHBoxLayout()
        views.setSpacing(theme.SPACING[1])
        self.walk_btn = _Button("Show walk")
        self.walk_btn.clicked.connect(self._show_walk)
        views.addWidget(self.walk_btn)
        self.day_btn = _Button("Show whole day")
        self.day_btn.setToolTip("From midnight to midnight (Home, when the timeline has the focus)")
        self.day_btn.clicked.connect(self._show_day)
        views.addWidget(self.day_btn)
        views.addStretch(1)
        right_lay.addLayout(views)
        self.timeline = StudyTimeline(self.thememgr)
        self.timeline.setMinimumHeight(self.timeline.minimumSizeHint().height())     # a short window shortens the list of problems, never a lane
        right_lay.addWidget(self.timeline, 3)
        self.timeline_legend = QLabel("Shaded: the walk.  Bar: data.  Thin line: wristband worn.  Striped: if shifted (a suggestion only).  "
                                      "Wheel or + and -: zoom.  Drag or arrow keys: move.")
        self.timeline_legend.setProperty("role", "caption")
        self.timeline_legend.setWordWrap(True)
        right_lay.addWidget(self.timeline_legend)
        self.findings = QTextBrowser()
        self.findings.setOpenLinks(False)
        self.findings.setAccessibleName("Problems found")
        self.findings.setMinimumHeight(36)                                   # only in the smallest window with a long line of news: it scrolls
        self.findings.setTabChangesFocus(True)
        self.findings.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        right_lay.addWidget(self.findings, 4)
        self.splitter.addWidget(right)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)

        order = (self.open_btn, self.cancel_btn, self.list, self.participant_btn, self.walk_btn, self.day_btn, self.timeline, self.findings)
        for a, b in zip(order, order[1:]):
            QWidget.setTabOrder(a, b)
        self.open_shortcut = QShortcut(QKeySequence("Ctrl+O"), self)
        self.open_shortcut.activated.connect(self.open_dialog)
        self.cancel_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.cancel_shortcut.activated.connect(self.cancel_scan)
        self.cancel_shortcut.setEnabled(False)

    def _style(self) -> None:
        t = theme.current()
        self.setStyleSheet(
            f"QTreeWidget, QTextBrowser {{ background: {t.panel}; border: 1px solid {t.border}; border-radius: 6px; }}"
            f"QTreeWidget:focus, QTextBrowser:focus {{ border: 1px solid {t.accent_text}; }}"
            f"QTreeWidget::item:selected {{ background: {t.selection}; color: {t.text}; }}"
            f"QHeaderView::section {{ background: {t.titlebar}; color: {t.text}; border: 0; border-bottom: 1px solid {t.border}; padding: 4px 6px; font-weight: 600; }}"
            f"QPushButton:focus {{ border: 2px solid {t.text}; }}"
            f"QLabel#StudyMessage {{ background: {t.raised}; border: 1px solid {t.border_strong}; border-radius: 6px; padding: 6px 10px; }}")

    def _theme_changed(self, _name: str) -> None:
        self._style()
        self.list.viewport().update()
        self._show_findings()

    def fit_to_screen(self) -> None:
        """The default size (1280 x 720), cut to the usable area of the screen (a 1366 x 768 laptop holds the window)."""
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

    # ------------------------------------------------------------------------------------------------------------------------------ keys
    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ShortcutOverride:
            pressed = QKeySequence(ev.keyCombination())
            if not any(own.isEnabled() and own.key() == pressed for own in (self.open_shortcut, self.cancel_shortcut)):
                ev.accept()                                  # the key goes to the widget that has the focus, never to a shortcut of an open viewer
                return True
        return super().event(ev)

    # ------------------------------------------------------------------------------------------------------------------------------ words
    def say(self, text: str) -> None:
        """The line of news and problems above the lists ("" hides it)."""
        self.message.setText(text)
        self.message.setVisible(bool(text))
        self._fit_legend()

    def _fit_legend(self) -> None:
        """In a window that is too short for everything the explanation under the timeline gives way, so that nothing is drawn over anything else."""
        news = self.message.heightForWidth(max(1, self.width() - 2 * theme.SPACING[2])) if self.message.text() else 0
        self.timeline_legend.setVisible(self.height() - max(0, news) >= LEGEND_FROM_H)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._fit_legend()

    # ------------------------------------------------------------------------------------------------------------------------------ the folder
    def saved_folder(self) -> str:
        """The folder that was read last, "" when there is none."""
        if self.settings is None:
            return ""
        value = self.settings.value(SETTINGS_KEY, "")
        return value if isinstance(value, str) else ""

    def _save_folder(self, folder: str) -> None:
        if self.settings is not None:
            self.settings.setValue(SETTINGS_KEY, folder)
            self.settings.sync()

    def open_dialog(self) -> None:
        start = self.info.root if self.info is not None else self.saved_folder()
        chosen = self._choose_folder(self, start)
        if chosen:
            self.open_folder(chosen)

    def open_folder(self, folder) -> None:
        """Read `folder` on a worker thread (a reading that runs already is given up). What is shown stays until the new folder has been read."""
        if self.scanner is not None:
            self.scanner.cancel()
        folder = os.path.abspath(str(folder))
        self.scanner = StudyScanner(folder, scan=self._scan, parent=self)
        self.scanner.progress.connect(self._scan_progress)
        self.scanner.finished.connect(self._scan_finished)
        self.scanner.failed.connect(self._scan_failed)
        self.say("")
        self.progress.setValue(0)
        self.progress_label.setText("Reading the study folder")
        self.folder_label.setText(folder)
        self.folder_label.setToolTip(_tip([folder]))
        self._set_scanning(True)
        self.scanner.start()

    @property
    def is_scanning(self) -> bool:
        return self.scanner is not None

    def _set_scanning(self, on: bool) -> None:
        had_focus = self.cancel_btn.hasFocus()
        self.empty.setText(READING_TEXT if on else EMPTY_TEXT)
        self.scan_row.setVisible(on)
        self.cancel_shortcut.setEnabled(on)
        if not on and had_focus:
            self.open_btn.setFocus()

    def _scan_done(self) -> None:
        self.scanner = None
        self._set_scanning(False)
        root = self.info.root if self.info is not None else ""
        self.folder_label.setText(root)
        self.folder_label.setToolTip(_tip([root]) if root else "")

    def cancel_scan(self) -> None:
        """Give up the reading that runs; what was shown before stays."""
        if self.scanner is None:
            return
        self.scanner.cancel()
        self._scan_done()
        self.say("Reading the folder was cancelled." + (" The study shown is the one read before." if self.info is not None else ""))

    def _scan_progress(self, fraction: float, text: str) -> None:
        self.progress.setValue(int(round(max(0.0, min(1.0, fraction)) * 1000)))
        if text:
            self.progress_label.setText(text)

    def _scan_finished(self, info) -> None:
        folder = self.scanner.folder if self.scanner is not None else info.root
        before = self.current_participant()
        self.info = info
        self._scan_done()
        self._save_folder(folder)
        self.setWindowTitle(f"GazeWake - study - {os.path.basename(os.path.normpath(info.root)) or info.root}")
        self._show_study((before.pid, before.day) if before is not None else None)
        self.studyLoaded.emit(info)

    def _scan_failed(self, message: str) -> None:
        folder = self.scanner.folder if self.scanner is not None else ""
        self.scanner = None
        self._scan_done()
        kept = " The study shown is the one read before." if self.info is not None else ""
        self.say(f"[!] This folder cannot be used: {folder}\n{message}{kept}")
        self.studyFailed.emit(message)

    # ------------------------------------------------------------------------------------------------------------------------------ the study on screen
    def _show_study(self, keep=None) -> None:
        self.list.blockSignals(True)
        self.list.fill(self.info.participants)
        self.list.blockSignals(False)
        self.stack.setCurrentWidget(self.splitter)
        left = self.list.wanted_width()
        self.splitter.widget(0).setMinimumWidth(left)                        # no column of the list is ever cut
        self.splitter.setSizes([left, max(1, self.width() - left)])
        if self.info.participants:
            chosen = next((i for i, p in enumerate(self.info.participants) if (p.pid, p.day) == keep), 0)
            self.list.setCurrentItem(self.list.topLevelItem(chosen))
            self.list.setFocus()
        self._selection_changed()

    def current_participant(self):
        index = self.list.index_of_current()
        if self.info is None or index is None or not 0 <= index < len(self.info.participants):
            return None
        return self.info.participants[index]

    def _selection_changed(self, *_args) -> None:
        p = self.current_participant()
        if p is not None:
            self.title.setText(f"{p.pid} - {day_text(p.day)}   ({STATUS_WORDS.get(p.status, p.status)})")
        else:
            self.title.setText("No participants were found in this folder." if self.info is not None and not self.info.participants else "")
        self.timeline.set_participant(p, self.info.settings if self.info is not None else None)
        can_open = p is not None and bool(p.zip_path)
        self.participant_btn.setEnabled(can_open)
        self.participant_btn.setToolTip("Open this participant in the viewer (Enter)" if can_open else
                                        "There is no single eye-tracker export (.zip file) for this participant, so there is nothing to open.")
        self.walk_btn.setEnabled(self.timeline.has_walk())
        self.walk_btn.setToolTip("The walk with a few minutes before and after (W, when the timeline has the focus)" if self.timeline.has_walk() else
                                 "There is no walk to show: it needs a usable GPS track.")
        self.day_btn.setEnabled(p is not None)
        self._show_findings()

    def _show_findings(self) -> None:
        self.findings.setHtml(findings_html(self.current_participant(), self.info, theme.current()))

    def _show_walk(self) -> None:
        self.timeline.show_walk()

    def _show_day(self) -> None:
        self.timeline.show_whole_day()

    # ------------------------------------------------------------------------------------------------------------------------------ the viewer
    def open_participant(self) -> bool:
        """Open the selected participant in the viewer. False when nothing was started: no export, or the viewer opened earlier did not close."""
        if self._opening:
            return False
        self._opening = True
        try:
            return self._open_selected()
        finally:
            self._opening = False

    def _open_selected(self) -> bool:
        p = self.current_participant()
        if p is None:
            return False
        label = f"{p.pid} - {day_text(p.day)}"
        if not p.zip_path:
            self.say(f"[!] {label} cannot be opened: there is no single eye-tracker export (.zip file) for this participant.")
            return False
        try:
            zone, zone_note = data.resolve_time_zone(self.info.settings.local_tz)
        except data.TimeZoneProblem as e:
            self.say(f"[!] {label} cannot be opened. {e}")
            return False
        options = {"label": label, "db_path": self.info.database_path or data.find_database(p.zip_path), "tz": zone}
        if zone_note:
            options["tz_note"] = zone_note
        if self.annotations_dir is not None:
            options["annotations_dir"] = self.annotations_dir
        if not self.close_viewer():
            self.say(f"The viewer window that is open did not close, so {label} was not opened.")
            return False
        self._serial += 1
        serial = self._serial
        try:
            launcher = self._launcher_factory(self.thememgr, p.zip_path, settings_path=self.settings_path, player_kind=self.player_kind,
                                              marks_dir=self.annotations_dir, **options)
            launcher.ready.connect(functools.partial(self._viewer_ready, serial, label, p.gpx_path))
            launcher.failed.connect(functools.partial(self._viewer_failed, serial, label))
            launcher.abandoned.connect(functools.partial(self._viewer_abandoned, serial, label))
            self.launcher = launcher
            self.say(f"Opening {label} in the viewer...")
            launcher.start()
        except Exception as e:                               # noqa: BLE001 - a viewer that cannot be made must be said, not end as nothing
            self.say(f"[!] {label} could not be opened. {e}")
            return False
        return True

    def close_viewer(self) -> bool:
        """Close the viewer opened earlier, in the normal way: its main window, or the loading window while it still reads. False when it refuses to close."""
        launcher = self.launcher
        if launcher is None:
            return True
        window, loading = getattr(launcher, "window", None), getattr(launcher, "load_window", None)
        try:
            if window is not None:
                if window.isVisible() and not window.close():
                    return False
            elif loading is not None:
                if not loading.close():
                    return False
        except RuntimeError:                                 # the Qt object is gone already
            window = None
        self._retired = [old for old in self._retired if self._still_loading(old)]
        if window is not None:
            try:
                window.deleteLater()                         # the recording's tables are large: the closed window is let go
                launcher.window = None
            except RuntimeError:
                pass
            QTimer.singleShot(0, gc.collect)                 # ... and what is left of it is freed on this (the GUI) thread
        else:
            self._retired.append(launcher)                   # its worker may still report once
        self.launcher = None
        return True

    @staticmethod
    def _still_loading(launcher) -> bool:
        try:
            return bool(launcher.load_window.loader.is_running)
        except (AttributeError, RuntimeError):
            return False

    def _viewer_ready(self, serial: int, label: str, gpx_path, window) -> None:
        if serial != self._serial or self.launcher is None:  # an earlier viewer that was given up and finished after all
            window.close()
            window.deleteLater()
            return
        if gpx_path:
            window.open_gpx(gpx_path)
        self.say(f"{label} is open in the viewer window.")

    def _viewer_failed(self, serial: int, label: str, message: str) -> None:
        if serial == self._serial:
            self.say(f"[!] {label} could not be opened. {message}")

    def _viewer_abandoned(self, serial: int, label: str) -> None:
        if serial == self._serial:
            self.say(f"Opening {label} was cancelled.")

    # ------------------------------------------------------------------------------------------------------------------------------ closing
    def closeEvent(self, ev) -> None:
        """Stops a reading. An open viewer is left as it is: the program ends when its last window is closed."""
        self.cancel_scan()
        super().closeEvent(ev)
