"""The study window: a study folder opened in the desktop app. A list of every participant with one status mark per data source, and for the selected participant the
data-check timeline (study_timeline.py), the problems in plain words and the buttons that open the participant in the viewer, fix the clock of a device, compare
the values of all participants and export their table; "Add data...", which copies new downloads into the study folder; and "Time zones...", where the two time
zones of the study are chosen. Nothing that exists in a study is ever changed or replaced: what is written into the study folder are GazeWake's own notes in its
folder _gazewake (the saved time changes, the time zones that were chosen, the prepared data of all participants, added weather tables) and the new files that the
person adds; an exported table goes where the person chooses.

    window = StudyWindow(thememgr, settings_path="settings.ini", folder="D:/walk-study")     # a separate top-level window; the folder is read on a worker thread
    window.show()

Keys: Ctrl+O opens a study folder, Escape stops what runs, the arrow keys choose a participant and Enter opens it; Tab moves between the list, the buttons, the
timeline (its keys: study_timeline.py) and the list of problems.

THE READING happens on a worker thread (`StudyScanner`, the pattern of loader.py): `cancel()` returns at once and after it nothing is reported any more. Opening a
participant, comparing values and exporting need the prepared data of all participants first (study_jobs.py), which are made on a worker thread too (`StudyJob`).
One of these runs at a time; while it runs, "Open participant", "Fix time...", "Compare values..." and "Export table..." are disabled and "Cancel" stops it.
Closing the window stops it and waits for it.

FIX TIME opens study_fix.FixTimeDialog. After a change was saved or taken back there, the study shown is out of date: nothing can be opened, fixed, compared or
exported until the folder has been read again (the window reads it when the dialog closes; when that reading fails or is cancelled, until a later reading
succeeds). A viewer that still loads is stopped, and a participant who is open in the viewer has to be opened again to show the change. A change saved outside
this window (a second GazeWake window) is noticed when one of these buttons or "Show this moment in the video" is used: nothing is opened, shown or saved then,
and the folder is read again.

TIME ZONES opens study_zonedialog.ZoneDialog for the study that is shown, or for the chosen folder that holds no data yet (a new study in another zone needs its zone
before its first files are added). The choice is saved in _gazewake/settings.json (study_settings.py). After it was saved, the study shown is out of date in the way
that a saved time change makes it (nothing can be opened, fixed, added, compared or exported until the folder has been read again, which the window does when the
dialog closes), and a comparison is marked so. A dialog that saved nothing, or was cancelled, leaves everything as it was.

COMPARE VALUES opens the "Compare values" window (study_compare.py), one for each study window, with the table of all participants as it has just been prepared;
pressing the button again brings it up to date. It is marked "Out of date" at once when a time change is saved or taken back (here or elsewhere) or the data of
the study turn out to be other ones, and it is closed when another study folder has been read or the study window is closed. "Show this moment in the video" there
goes the way of "Open participant" (a viewer that is open for this participant with the same data is used as it is) and then moves the video to the start of
that minute; what the video shows, or why nothing was opened, is said in both windows.

ADD DATA opens study_adddialog.AddDataDialog for the study that is shown, also with files and folders that were dropped on the window (a drop is only ever
taken as a copy, and never chooses the study folder). While it is open nothing else runs and no folder is read. From the moment it begins to copy, the study
shown counts as out of date, a comparison is marked so, and a viewer that still loads is stopped; when the dialog is closed the folder is read again and the
first participant who got files is selected. When it added nothing, the study shown is as before. A chosen folder that holds no data yet is shown as such
(`new_folder`), and "Add data..." can start a study in it.

WHAT COMES BACK. What the person changes in this window is there the next time, with nothing to save by hand (ui_memory.py, in the settings file; nothing
without one): the size and place of the window and whether it is maximised, the line between the list and the right side, the widths of the list's columns,
"Show walk" or "Show whole day" (the choice holds for every participant that is then shown) and the selected participant, for the folder it was chosen in
only; also where "Export table..." saved last and, while no study has been read yet, the folder chosen last. The dialogs and the "Compare values" window are
given the same memory (`ui_memory`) for what they keep.

KEYS AND THE VIEWER. The viewer's keys (Space, the arrows, Home, A, 1 to 9, Delete ...) act from every window of the program. The study window keeps every key that
is pressed in it for itself (`StudyWindow.event`), so that typing here never moves a video or makes a mark.

THE VIEWER of a participant is the program's own (`window.Launcher`: a small loading window, then the main window). One at a time: the one opened earlier is closed
first, in the normal way, and when it refuses to close (marks that could not be saved) nothing new is opened. It is given the prepared data of all participants,
which hold the times with the saved changes; whether the GPS file is opened in it as well, and what the person is told, study_jobs.py decides. When the data cannot
be prepared, a participant without saved time changes is opened as before (the older database of the study and the GPS file), one with changes is not opened.
Closing the study window leaves an open viewer alone; the program ends when its last window is closed, as Qt does it.
"""
from __future__ import annotations

import functools
import gc
import html
import os
import threading
import time
import traceback
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSettings, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QGuiApplication, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton, QSizePolicy, QSplitter,
                               QStackedWidget, QMessageBox, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTextBrowser, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from gazewake import localpath

from . import data, icons, screens, study_jobs, theme
from .scale import format_time
from .study_model import SEVERITIES, SOURCE_NAMES, SOURCES, StudyError, StudyTable
from .study_timeline import LocalClock, StudyTimeline, day_text
from .ui_memory import UiMemory, keep_columns, keep_splitter, keep_window

__all__ = ["StudyWindow", "StudyScanner", "StudyJob", "ParticipantList", "STATUS_SYMBOLS", "STATUS_WORDS", "SEVERITY_SYMBOLS", "SEVERITY_WORDS", "SETTINGS_KEY",
           "findings_html", "ADJUSTED_ROLE", "ADJUSTED_WORD", "OPEN_AGAIN", "STOPPED_OPENING", "STALE_TEXT", "TOO_LATE", "EXPORT_CANCELLED",
           "EXPORT_NOT_REPLACED", "COMPARE_CANCELLED", "NOT_SHOWN", "NOT_COMPARED", "OUTDATED_OUTSIDE", "OUTDATED_DATA", "ADD_OPEN", "STALE_ADDED",
           "STOPPED_ADDING", "OUTDATED_ADDING", "OUTDATED_ADDED", "ADD_BROKE_OFF", "ADD_LEFT_BEHIND", "ZONES_OPEN", "STALE_ZONES", "STOPPED_ZONES", "OUTDATED_ZONES",
           "ZONES_SAVED", "NEW_FOLDER_TEXT", "NEW_FOLDER_SAID",
           "UNREAD_TEXT", "STILL_EMPTY", "DROP_REFUSED", "DROP_NEEDS_FOLDER", "DROP_BUSY"]

SETTINGS_KEY = "study/folder"                          # the folder that was read last, in the settings file of the program
WINDOW_MEMORY, SPLIT_MEMORY, COLUMNS_MEMORY = "study/window", "study/split", "study/columns"      # what the person arranges (ui_memory.py)
WHOLE_DAY_MEMORY, SELECTED_MEMORY = "study/whole_day", "study/selected"                           # ... and chooses
STUDY_CHOOSER = "study"                                # the folder chosen last for "Open study folder...": where it starts when no study was ever read
KIND_MEMORY, EXPORT_FOLDER = "export/kind", "export"   # of "Export table...": the kind of table, and the name of the folder of its save dialog
EXPORT_KINDS = ("excel", "standard")
DEFAULT_SIZE = (1280, 720)
MIN_SIZE = (890, 430)                                   # everything can be seen at this size; it fits a 1366 x 768 screen, also at 150 % scaling (895 x 432 of room)
STATUS_SYMBOLS = {"ok": "OK", "check": "?", "problem": "!", "missing": "-"}                # never colour alone: every mark has its own sign
STATUS_WORDS = {"ok": "fine", "check": "please check", "problem": "problem", "missing": "not found"}
SEVERITY_SYMBOLS = {"problem": "!", "check": "?", "note": "i"}
SEVERITY_WORDS = {"problem": "Problem", "check": "Please check", "note": "Note"}
SHORT_NAMES = {"eye": "Eye", "gps": "GPS", "wrist": "Wrist", "air": "Air", "weather": "Weather"}
STATUS_ROLE = Qt.ItemDataRole.UserRole + 1             # the status of a cell of the participant list
ADJUSTED_ROLE = Qt.ItemDataRole.UserRole + 2           # the day cell of a participant whose times are changed by a saved correction
ADJUSTED_WORD = "adjusted"
ADJUSTED_ROW_H = 34                                    # such a row has two lines in its day cell: the day, and the word below it
FIRST_SOURCE_COLUMN = 2
BADGE_W, BADGE_H = 24, 18
LEGEND_FROM_H = 430                                    # the explanation under the timeline is shown when the window, less the line of news, is at least this high
EMPTY_TEXT = ("No study is open.\n\nChoose \"Open study folder...\" and pick the folder that holds the study: it has one folder for each day (named with six digits: "
              "year, month, day), with one folder for each participant (P01, P02, ...) in it. For a new study, pick an empty folder.\n\nThe data files in it "
              "are never changed. GazeWake keeps its own notes (saved time changes and prepared data) in a folder named _gazewake inside the study folder.")
NEW_FOLDER_TEXT = ("This folder holds no walk data yet.\n\nTo start a new study in it, choose \"Add data...\" and pick the files that you downloaded, or "
                   "drop them on this window. They are copied into the folders that a study needs; your downloads are not changed.\n\nIf you meant a study "
                   "that exists, choose \"Open study folder...\" and pick its folder.")
NEW_FOLDER_SAID = "No walk data were found in this folder. \"Add data...\" can start a new study in it."
UNREAD_TEXT = ("Files were added to this folder, and it has not been read since, so nothing of it can be shown yet.\n\nChoose \"Open study folder...\" and "
               "pick the folder again.")
STILL_EMPTY = "The folder holds no walk data yet: add the eye-tracker exports, GPS tracks or wristband tables too."
READING_TEXT = "Reading the study folder.\n\nA large study takes a while. Nothing in the folder is changed."
CLOSE_WAIT_S = 30.0                                    # closing the window waits at most this long for the work that runs to stop
OPEN_AGAIN = "Open the participant again to see the change."
STOPPED_OPENING = "The participant that was being opened was stopped, because it would have shown the earlier times. Open it again to see the change."
STALE_TEXT = ("A time change was saved or taken back, and the study folder has not been read again since. Until it has, nothing can be opened, fixed, "
              "compared or exported: choose \"Open study folder...\" and pick the study folder again.")
TOO_LATE = "The files are being saved at this moment, so this can no longer be stopped. It takes only a moment."
EXPORT_CANCELLED = "Exporting the table was cancelled. No table was saved."
EXPORT_NOT_REPLACED = ("The table was not exported and nothing was written, so no file was replaced. To export it, press \"Export table...\" again and choose "
                       "another name.")
COMPARE_CANCELLED = "Comparing the values was cancelled."
NOT_COMPARED = "The values were not compared."
NOT_SHOWN = "The moment was not shown."
OUTDATED_OUTSIDE = ("[!] Out of date: after these numbers were worked out, the saved time changes of this study were changed elsewhere (for example in a "
                    "second GazeWake window), or their file can no longer be read. Press \"Compare values...\" in the study window to work them out again.")
OUTDATED_DATA = ("[!] Out of date: the data of the study are no longer the ones that these numbers were worked out from. Press \"Compare values...\" in the study "
                 "window to work them out again.")
OUTDATED_ADDING = ("[!] Out of date: adding files to the study was begun after these numbers were worked out. Press \"Compare values...\" in the study window "
                   "to work them out again.")
OUTDATED_ADDED = ("[!] Out of date: files were added to the study after these numbers were worked out. Press \"Compare values...\" in the study window to work "
                  "them out again.")
ADD_OPEN = "Close the \"Add data\" window first."
ZONES_OPEN = "Close the \"Time zones\" window first."
STALE_ZONES = ("The time zones of the study were changed, and the study folder has not been read again since. Until it has, nothing can be opened, fixed, added, "
               "compared or exported: choose \"Open study folder...\" and pick the study folder again.")
STOPPED_ZONES = "The participant that was being opened was stopped, because it would have shown the earlier time zones. Open it again."
OUTDATED_ZONES = ("[!] Out of date: the time zones of the study were changed after these numbers were worked out. Press \"Compare values...\" in the study "
                  "window to work them out again.")
ZONES_SAVED = "The time zones were saved."
STALE_ADDED = ("Files were added to the study folder, and it has not been read again since. Until it has, nothing can be opened, fixed, added, compared or "
               "exported: choose \"Open study folder...\" and pick the study folder again.")
STOPPED_ADDING = "The participant that was being opened was stopped, because adding files to the study had begun. Open it again."
ADD_BROKE_OFF = "[!] Adding the files broke off, and some of them may have been added."
ADD_LEFT_BEHIND = "Some files of what could not be added completely could not be removed again: they are still in the study folder."
DROP_REFUSED = ("[!] Nothing was added. Web addresses and files on a network cannot be added: download or copy them to this PC first, then drop those "
                "files.")
DROP_BUSY = "[!] Nothing was added: files are being copied just now. Drop them again when that is finished."
DROP_NEEDS_FOLDER = ("Nothing was added: first choose the study folder with \"Open study folder...\" (for a new study, an empty folder), then drop the files "
                     "again. A dropped folder does not choose the study folder.")
_RUNNING: set = set()                                  # scanners and jobs whose worker has not ended yet (kept alive on purpose)


def _status_colour(t: theme.Tokens, status: str) -> str:
    return {"ok": t.lane_fixation, "check": t.lane_saccade, "problem": t.lane_blink, "note": t.series[5]}.get(status, t.text_faint)


def _tip(lines) -> str:
    """A tool tip that is shown as the plain text it is (file names can hold '<')."""
    return "<qt>" + "<br>".join(html.escape(str(line)) for line in lines) + "</qt>"


def _folder_key(folder: str) -> str:
    """A folder as it is compared with another one (from its text only)."""
    return os.path.normcase(os.path.normpath(folder))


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


def _can_start_study(folder, error) -> bool:
    """Of a folder that the reading refused with `error`: was it refused for having no study data, and does it hold nothing yet, so that "Add data..." can
    start a study in it? (Asked on the worker thread.)"""
    try:
        from . import study_add, study_scan
        return isinstance(error, study_scan.NoStudyData) and study_add.can_start_study(folder)
    except Exception:                                        # noqa: BLE001 - not known counts as no; the reason why the folder cannot be read is said
        return False


class StudyScanner(QObject):
    """Reads one study folder on a worker thread. `progress(fraction, sentence)`, then `finished(StudyInfo)` or `failed(sentence)`, all in the thread of this object
    (the GUI thread). `cancel()` never waits: after it returns nothing is emitted any more, not even what the worker had already sent; the worker is asked to stop
    (`cancelled()` of the scan function) and a daemon thread that is in the middle of a file is left to end by itself. `startable(folder, error)`: asked on the
    worker after a folder was refused (StudyError); its answer is `can_start` when `failed` arrives."""

    progress = Signal(float, str)
    finished = Signal(object)
    failed = Signal(str)
    _sent_progress = Signal(float, str)                      # worker -> the object's own thread
    _sent_end = Signal(bool, object)
    memory_sentence = "There is not enough free memory on this PC to read this study folder. Close other programs and try again."
    unexpected_sentence = "The study folder could not be read because of an unexpected error ({kind})."

    def __init__(self, folder, scan=None, parent: QObject | None = None, startable=None):
        super().__init__(parent)
        self.folder = str(folder)
        self._scan = scan if scan is not None else _default_scan
        self._startable = startable
        self.can_start = False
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
            if self._startable is not None and not self._cancel:
                self.can_start = bool(self._startable(self.folder, e))
            self._send(self._sent_end, False, str(e))
        except MemoryError:
            self._send(self._sent_end, False, self.memory_sentence)
        except Exception as e:                               # noqa: BLE001 - after a cancel this is the scan's way to stop and _send drops it
            self.error_detail = traceback.format_exc()
            self._send(self._sent_end, False, self.unexpected_sentence.format(kind=type(e).__name__))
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


def _after_others(others: tuple, work, _folder, progress=None, cancelled=None):
    """The work of a job, begun when the workers of earlier jobs have ended. A job that is cancelled while it waits does nothing."""
    for other in others:
        while not other.wait(0.05):
            if cancelled():
                return None
    return None if cancelled() else work(progress=progress, cancelled=cancelled)


class StudyJob(StudyScanner):
    """One piece of background work of the study window (preparing the data of all participants, or an export): `work(progress=, cancelled=)` on a worker thread,
    with the signals and the cancel of StudyScanner; `finished` carries what `work` returned. `after`: jobs that were given up but may still be in the middle of
    a file; the work begins when they have ended, so that only one job works at a time."""

    memory_sentence = study_jobs.NO_MEMORY
    unexpected_sentence = "An unexpected error stopped it ({kind})."

    def __init__(self, work, after=(), parent: QObject | None = None):
        super().__init__("", scan=functools.partial(_after_others, tuple(after), work), parent=parent)


# ---------------------------------------------------------------------------------------------------------------------------------- the list
class _StatusDelegate(QStyledItemDelegate):
    """Draws the status of a cell as a small framed mark with its sign ("OK", "?", "!", "-"); in the first column the worst status stands before the participant.
    The day cell of a participant with saved time changes has the word "adjusted" under the day."""

    def _paint_adjusted(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        style = opt.widget.style() if opt.widget is not None else QGuiApplication.instance().style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        t = theme.current()
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, opt, opt.widget) + 1
        r = QRectF(option.rect).adjusted(margin, 1, 0, -1)
        half = r.height() / 2.0
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        painter.save()
        painter.setFont(opt.font)
        painter.setPen(QColor(t.text))
        painter.drawText(QRectF(r.x(), r.y(), r.width(), half), left, text)
        small = QFont(opt.font)
        small.setPixelSize(theme.FONT_PX["caption"])
        small.setBold(True)
        painter.setFont(small)
        painter.setPen(QColor(t.accent_text))
        painter.drawText(QRectF(r.x(), r.y() + half, r.width(), half), left, ADJUSTED_WORD)
        painter.restore()

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        if index.data(ADJUSTED_ROLE):
            self._paint_adjusted(painter, option, index)
            return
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
        return QSize(s.width(), max(s.height(), ADJUSTED_ROW_H if index.data(ADJUSTED_ROLE) else 28))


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
        self.setUniformRowHeights(False)                    # a participant with saved time changes has a higher row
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
        self.keeper = None                                  # what keeps the widths that the person drags (ui_memory.ColumnKeeper), when there is one
        self.itemDoubleClicked.connect(self._double_clicked)

    def _double_clicked(self, _item, _column: int) -> None:
        self.openRequested.emit()

    def keyPressEvent(self, ev) -> None:
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not ev.isAutoRepeat():
            self.openRequested.emit()
            ev.accept()
            return
        super().keyPressEvent(ev)

    def fill(self, participants, adjusted=()) -> None:
        """`adjusted`: for each participant the saved time changes that are in force, one line each (none: no mark)."""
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
            changes = adjusted[index] if index < len(adjusted) else []
            if changes:
                item.setData(1, ADJUSTED_ROLE, True)
                item.setData(1, Qt.ItemDataRole.AccessibleTextRole, f"{day_text(p.day)}, {ADJUSTED_WORD}")
                tip = _tip([f"{p.pid}, {day_text(p.day)}: {STATUS_WORDS.get(overall, overall)}",
                            "Adjusted: these saved time changes are in force (the files are not changed).", *changes])
                item.setToolTip(0, tip)
                item.setToolTip(1, tip)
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
        if self.keeper is not None:
            self.keeper.apply()                             # the widths that the person gave them (`wanted_width` stays that of the words and marks)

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


def _default_fix_dialog(info, participant, parent: QWidget):
    from .study_fix import FixTimeDialog
    return FixTimeDialog(info, participant, parent)                            # it takes the look (thememgr) from the study window


def _default_add_dialog(folder: str, info, parent: QWidget, paths):
    from .study_adddialog import AddDataDialog
    return AddDataDialog(folder, info, parent, paths)                          # it takes the look (thememgr) from the study window


def _default_zone_dialog(folder: str, data_folder: str, parent: QWidget):
    from .study_zonedialog import ZoneDialog
    return ZoneDialog(folder, data_folder, parent)                             # it takes the look (thememgr) and the memory (ui_memory) from the study window


def _added_words(reports) -> str:
    """What the copies of one "Add data" dialog did, from what its `added` brought (study_add.Report, or None for a copy that broke off)."""
    if not reports or any(r is None for r in reports):
        return ADD_BROKE_OFF
    parts = ["Adding was stopped."] if any(r.cancelled for r in reports) else []
    n = sum(r.files_added for r in reports)
    if n:
        parts.append(f"{n} {'file was' if n == 1 else 'files were'} added to the study.")
    if any(r.left_behind for r in reports):
        parts = ["[!]", *parts, ADD_LEFT_BEHIND]
    return " ".join(parts)


def _ask_export_style(parent: QWidget, excel: bool):
    from .study_exportui import ask_style
    return ask_style(parent, excel, getattr(parent, "ui_memory", None))


def _ask_export_file(parent: QWidget, start: str) -> str:
    from .study_exportui import choose_save
    return choose_save(parent, start)


def _ask_replace(parent: QWidget, files) -> bool:
    from .study_exportui import ask_replace
    return ask_replace(parent, files)


def _show_notice(window, text: str) -> None:
    """What the person has to know about the participant just opened, in a box on the viewer window, because the study window may lie behind it. The box is
    not waited for."""
    if not isinstance(window, QWidget):
        return
    box = QMessageBox(window)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.setWindowTitle("GazeWake")
    box.setIcon(QMessageBox.Icon.Warning if text.startswith("[!]") else QMessageBox.Icon.Information)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(text.split("] ", 1)[-1])
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.open()


def _shifts_shown(window, annotations_dir) -> dict:
    """The time shifts saved by the viewer itself that act on what this viewer window shows now or may show: the route (the GPS file may still be on its way)
    and the lines it has."""
    rec = getattr(window, "rec", None)
    if rec is None:
        return {}
    try:
        shown = {t.source for t in rec.tracks} | {"route"}
        return {name: x for name, x in data.saved_shifts(rec, annotations_dir).items() if name in shown}
    except Exception:                                        # noqa: BLE001 - a sentence that cannot be worked out must not stop the opening
        return {}


def _bring_up(window) -> None:
    """A window of the program in front of the others (a minimised one comes back as it was)."""
    window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    window.raise_()
    window.activateWindow()


def _recording_of(window) -> str:
    """The recording number of the recording that a viewer window holds ("" when it has none), as the viewer itself looks it up in a database."""
    try:
        return window.rec.session.neon.recording_id
    except AttributeError:
        return ""


@dataclass(frozen=True)
class _Opening:
    """What "Open participant" was pressed for, as it was at that moment."""
    info: object
    participant: object
    label: str
    zone: str
    zone_note: str
    changes: tuple                                       # the saved time changes in force for this participant
    moment: int | None = None                            # "Show this moment in the video": the start (UTC s) of the minute that the video is moved to


@dataclass(frozen=True)
class _Shown:
    """The participant that the open viewer was given, and the data it was given."""
    launcher: object
    participant: tuple                                   # _who(participant)
    stamp: str | None                                    # study_jobs.data_stamp of the prepared data


def _who(participant) -> tuple:
    return (participant.pid, participant.day, participant.folder)


def _stamped(prepare, info, participant, progress=None, cancelled=None):
    """The preparation of "Open participant" with the stamp of the data that it was made from (taken before they are read)."""
    stamp = study_jobs.data_stamp(info)
    found = prepare(info, participant, progress=progress, cancelled=cancelled)
    found.stamp = stamp
    return found


class StudyWindow(QWidget):
    """See the module's own text.

    `studyLoaded(StudyInfo)` after a folder was read, `studyFailed(sentence)` when it cannot be used. For tests: `scan(folder, progress=, cancelled=)` replaces
    study_scan.scan_study (the "Fix time" dialog does not use it), `launcher_factory` replaces window.Launcher (the same arguments),
    `choose_folder(parent, start) -> path or ""` replaces the folder dialog, `prepare(info, participant, progress=, cancelled=) -> study_jobs.Prepared`,
    `export(info, path, style, progress=, cancelled=, gate=, replace=) -> (table file, notes file)` (`replace` only when the person agreed to replace
    files) and `compare(info, progress=, cancelled=) -> study_jobs.Comparison`
    replace the three jobs of study_jobs,
    `fix_dialog(info, participant, parent)` makes the "Fix time" dialog, `add_dialog(folder, info or None, parent, paths)` the "Add data" dialog,
    `zone_dialog(folder, data_folder, parent)` the "Time zones" dialog, and
    `choose_style(parent, excel) -> "excel", "standard" or None`, `choose_save(parent, start) -> path or ""` and `ask_replace(parent, files) -> bool` (replace
    these files that are there already?) replace the questions of the export.
    `notice(viewer window, sentence)` replaces the box on the viewer that repeats a sentence marked "[?]" or "[!]" after opening.
    `annotations_dir` is the program's `--annotations-dir` (the folder of the marks and saved time shifts) for the viewers that this window opens."""

    studyLoaded = Signal(object)
    studyFailed = Signal(str)

    def __init__(self, thememgr, settings_path=None, player_kind: str = "auto", folder=None, parent: QWidget | None = None, *, scan=None, launcher_factory=None,
                 choose_folder=None, annotations_dir=None, prepare=None, export=None, fix_dialog=None, choose_style=None, choose_save=None, notice=None,
                 compare=None, add_dialog=None, ask_replace=None, zone_dialog=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.thememgr, self.settings_path, self.player_kind = thememgr, settings_path, player_kind
        self.annotations_dir = annotations_dir
        self._scan = scan
        self._launcher_factory = launcher_factory if launcher_factory is not None else _default_launcher
        self._notice = notice if notice is not None else _show_notice
        self._choose_folder = choose_folder if choose_folder is not None else _ask_for_folder
        self.settings = QSettings(str(settings_path), QSettings.Format.IniFormat) if settings_path else None
        self.ui_memory = UiMemory(self.settings)            # what the person changes is there the next time; the dialogs take it from here
        self.window_keeper = self.split_keeper = None       # what keeps the window's place and the splitter (None without a settings file)
        self._whole_day = self.ui_memory.get_bool(WHOLE_DAY_MEMORY, False)          # "Show whole day" was chosen last, not "Show walk"
        self._choosing = False                              # the program itself is selecting a participant: not a choice that is kept
        self.info = None                                    # the StudyInfo that is shown
        self.scanner: StudyScanner | None = None            # the reading that runs now
        self.launcher = None                                # the viewer opened last (kept so that its windows are not collected)
        self._retired: list = []                            # launchers that were closed while they were still loading
        self._serial = 0                                    # counts the viewers: a late report of an earlier one is recognised
        self._opening = False                               # an opening is under way (a viewer that asks before it closes runs the program's events meanwhile)
        self._loading = None                                # the serial of the viewer that still loads
        self._prepare, self._export, self._compare = prepare, export, compare
        self._fix_factory = fix_dialog if fix_dialog is not None else _default_fix_dialog
        self._choose_style = choose_style if choose_style is not None else _ask_export_style
        self._choose_save = choose_save if choose_save is not None else _ask_export_file
        self._ask_replace = ask_replace if ask_replace is not None else _ask_replace
        self.job: StudyJob | None = None                    # the preparation or export that runs now
        self._jobs: list = []                               # every job whose worker may still run
        self._gate = None                                   # of an export: whether it can still be stopped
        self._job_words = self._job_stopped_words = ""
        self._job_moment = None                             # of the job that runs: the minute asked for with "Show this moment in the video", if that is what for
        self.comparison = None                              # the "Compare values" window (study_compare.CompareWindow), once it has been asked for
        self._compare_stamp = self._compare_root = None     # of its numbers: study_jobs.data_stamp of their data, and the study folder
        self._shown: _Shown | None = None                   # what the viewer that is open was given
        self._loading_moment = None                         # the moment that the viewer that still loads is to show
        self.fix_dialog = None                              # the "Fix time" dialog that is open
        self._fix_changed_something = self._stopped_viewer = False
        self.stale = False                                  # the study was changed and the folder has not been read since
        self._stale_why = STALE_TEXT                        # ... and what is said about that
        self._add_factory = add_dialog if add_dialog is not None else _default_add_dialog
        self._zone_factory = zone_dialog if zone_dialog is not None else _default_zone_dialog
        self.zone_dialog = None                             # the "Time zones" dialog that is open ...
        self._zone_folder = ""                              # ... its study folder
        self._zones_saved = self._zones_stopped_viewer = False         # ... whether it saved the zones, and whether that stopped a viewer that still loaded
        self.add_dialog = None                              # the "Add data" dialog that is open ...
        self._add_folder = ""                               # ... its study folder
        self._add_reports: list = []                        # ... what its `added` brought
        self._add_began = self._add_marked = self._add_stopped_viewer = False       # ... and what its first copy did to this window
        self.new_folder = ""                                # the chosen folder that holds no data yet (`info` is then None)
        self._select_after = None                           # of a reading after adding: the (participant, day) that is selected when it has arrived
        self._pending_note = None                           # of a reading after a change: what is said when it has arrived ("" clears the line)
        self._asking = False                                # a question of the export is on the screen
        self._closing = False
        self.setObjectName("StudyWindow")
        self.setWindowTitle("GazeWake - study")
        self.setWindowIcon(icons.app_icon())
        self._build()
        self.setMinimumSize(*MIN_SIZE)
        self._style()
        if thememgr is not None:
            thememgr.changed.connect(self._theme_changed)
        self.fit_to_screen()
        self._keep_arrangement()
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
        self.open_btn.setToolTip("Choose the folder of a study (Ctrl+O). Its data files are never changed.")
        self.open_btn.clicked.connect(self.open_dialog)
        top.addWidget(self.open_btn)
        self.folder_label = _PathLabel("")
        self.folder_label.setProperty("role", "dim")
        self.folder_label.setTextFormat(Qt.TextFormat.PlainText)
        self.folder_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)      # a long path never widens the window
        top.addWidget(self.folder_label, 1)
        self.add_btn = _Button("Add data...")                       # about the study folder too
        self.add_btn.clicked.connect(self._add_pressed)
        top.addWidget(self.add_btn)
        self.zone_btn = _Button("Time zones...")                    # about the study folder too: the clocks that its files are read with
        self.zone_btn.clicked.connect(self._zones_pressed)
        top.addWidget(self.zone_btn)
        self.compare_btn = _Button("Compare values...")             # about everyone, so it stands with the study folder (and the row below has no room left)
        self.compare_btn.clicked.connect(self.compare_values)
        top.addWidget(self.compare_btn)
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
        self.cancel_btn.clicked.connect(self.cancel)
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
        self.list.currentItemChanged.connect(self._remember_selection)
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
        views.setSpacing(theme.SPACING[0])
        self.walk_btn = _Button("Show walk")
        self.walk_btn.clicked.connect(self._show_walk)
        views.addWidget(self.walk_btn)
        self.day_btn = _Button("Show whole day")
        self.day_btn.setToolTip("From midnight to midnight (Home, when the timeline has the focus)")
        self.day_btn.clicked.connect(self._show_day)
        views.addWidget(self.day_btn)
        views.addStretch(1)
        self.fix_btn = _Button("Fix time...")
        self.fix_btn.clicked.connect(self.fix_time)
        views.addWidget(self.fix_btn)
        self.export_btn = _Button("Export table...")
        self.export_btn.clicked.connect(self.export_table)
        views.addWidget(self.export_btn)
        for button in (self.walk_btn, self.day_btn, self.fix_btn, self.export_btn):
            button.setProperty("compact", True)                      # the four buttons fit one row in the smallest window
        right_lay.addLayout(views)
        self.timeline = StudyTimeline(self.thememgr)
        self.timeline.setMinimumHeight(self.timeline.minimumSizeHint().height())     # a short window shortens the list of problems, never a lane
        self.timeline.viewChosen.connect(self._view_chosen)                          # its keys W and Home choose as the two buttons do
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

        order = (self.open_btn, self.add_btn, self.zone_btn, self.compare_btn, self.cancel_btn, self.list, self.participant_btn, self.walk_btn, self.day_btn, self.fix_btn,
                 self.export_btn, self.timeline, self.findings)
        for a, b in zip(order, order[1:]):
            QWidget.setTabOrder(a, b)
        self.open_shortcut = QShortcut(QKeySequence("Ctrl+O"), self)
        self.open_shortcut.activated.connect(self.open_dialog)
        self.cancel_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.cancel_shortcut.activated.connect(self.cancel)
        self.cancel_shortcut.setEnabled(False)
        self.setAcceptDrops(True)
        for part in self.findChildren(QWidget):                  # a part that takes drops itself (the list of problems) would swallow them: all go to
            part.setAcceptDrops(False)                           # the window
        self._update_buttons()

    def _style(self) -> None:
        t = theme.current()
        self.setStyleSheet(
            f"QTreeWidget, QTextBrowser {{ background: {t.panel}; border: 1px solid {t.border}; border-radius: 6px; }}"
            f"QTreeWidget:focus, QTextBrowser:focus {{ border: 1px solid {t.accent_text}; }}"
            f"QTreeWidget::item:selected {{ background: {t.selection}; color: {t.text}; }}"
            f"QHeaderView::section {{ background: {t.titlebar}; color: {t.text}; border: 0; border-bottom: 1px solid {t.border}; padding: 4px 6px; font-weight: 600; }}"
            f"QPushButton[compact=\"true\"] {{ padding-left: 9px; padding-right: 9px; }}"
            f"QPushButton[primary=\"true\"]:disabled {{ background: {t.raised}; border-color: {t.border}; color: {t.text_faint}; }}"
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

    # ------------------------------------------------------------------------------------------------------------------------------ what is remembered
    def _keep_arrangement(self) -> None:
        """The window's size and place, the splitter and the list's columns: as the person left them (fitted to the screens that exist now), and kept from now
        on. Called before the window is shown."""
        if not self.ui_memory.stores:
            return
        self.window_keeper = keep_window(self, self.ui_memory, WINDOW_MEMORY)
        self.window_keeper.restore()
        self.split_keeper = keep_splitter(self.splitter, self.ui_memory, SPLIT_MEMORY)
        draggable = [c for c in range(self.list.columnCount()) if c != 1]            # the day takes what is left
        self.list.keeper = keep_columns(self.list.header(), self.ui_memory, COLUMNS_MEMORY, draggable)

    def _remember_selection(self, *_args) -> None:
        """The participant that is selected now was chosen by the person (or by what the person asked for): it is the selected one the next time that this
        folder is read."""
        p = self.current_participant()
        if p is not None and self.info is not None and not self._choosing:
            self.ui_memory.put_data(SELECTED_MEMORY, {"folder": self.info.root, "pid": p.pid, "day": p.day})

    def _remembered_participant(self, root: str):
        """(number, day) of the participant chosen last in the folder `root`; None when none is remembered for it."""
        kept = self.ui_memory.get_data(SELECTED_MEMORY, kind=dict) or {}
        folder, pid, day = kept.get("folder"), kept.get("pid"), kept.get("day")
        if not all(isinstance(v, str) and "\0" not in v for v in (folder, pid, day)) or _folder_key(folder) != _folder_key(root):
            return None
        return pid, day

    def _view_chosen(self, whole_day: bool) -> None:
        """"Show walk" (False) or "Show whole day" (True) was chosen, with the button or the key."""
        if self.current_participant() is None:
            return
        self._whole_day = bool(whole_day)
        self.ui_memory.put(WHOLE_DAY_MEMORY, self._whole_day)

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
        self._fit_room()

    def _fit_room(self) -> None:
        """In a window that is too short for everything, first the explanation under the timeline gives way and then, under a long line of news or while
        something runs, the list of problems, so that nothing is drawn over anything else."""
        gap = theme.SPACING[1]
        news = max(0, self.message.heightForWidth(max(1, self.width() - 2 * theme.SPACING[2]))) if self.message.text() else 0
        row = self.scan_row.sizeHint().height() + gap if self.scanner is not None or self.job is not None else 0
        self.timeline_legend.setVisible(self.height() - news - row >= LEGEND_FROM_H)
        rows = (self.open_btn.sizeHint().height(), self.participant_btn.sizeHint().height(), self.walk_btn.sizeHint().height(), self.timeline.minimumHeight(),
                self.findings.minimumHeight())
        needed = 2 * theme.SPACING[2] + sum(rows) + (len(rows) - 1) * gap + row + (news + gap if news else 0)
        self.findings.setVisible(self.height() >= needed - gap)       # (with less than one gap missing, Qt narrows the spacing and nothing overlaps)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._fit_room()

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
        if self.add_dialog is not None:
            self.say(ADD_OPEN)
            return
        if self.zone_dialog is not None:
            self.say(ZONES_OPEN)
            return
        start = self.info.root if self.info is not None else self.new_folder or self.saved_folder() or self.ui_memory.folder(STUDY_CHOOSER)
        chosen = self._choose_folder(self, start)
        if chosen:
            self.ui_memory.remember_folder(STUDY_CHOOSER, chosen, is_folder=True)
            self.open_folder(chosen)

    def open_folder(self, folder) -> None:
        """Read `folder` on a worker thread (a reading or a job that runs already is given up; an export that is saving its files at this moment is let finish,
        and then nothing is read). What is shown stays until the new folder has been read. Nothing is read while the "Add data" dialog is open: files may be
        on their way into the folder."""
        if self.add_dialog is not None:
            self.say(ADD_OPEN)
            return
        if self.zone_dialog is not None:
            self.say(ZONES_OPEN)
            return
        stopped = self._job_stopped_words if self.job is not None else ""
        if not self.cancel_job():
            return
        if self.scanner is not None:
            self.scanner.cancel()
        self._pending_note = self._select_after = None
        folder = os.path.abspath(str(folder))
        self.scanner = StudyScanner(folder, scan=self._scan, parent=self, startable=_can_start_study)
        self.scanner.progress.connect(self._scan_progress)
        self.scanner.finished.connect(self._scan_finished)
        self.scanner.failed.connect(self._scan_failed)
        self.say(stopped)
        self.progress.setValue(0)
        self.progress_label.setText("Reading the study folder")
        self.folder_label.setText(folder)
        self.folder_label.setToolTip(_tip([folder]))
        self._update_busy()
        self.scanner.start()

    @property
    def is_scanning(self) -> bool:
        return self.scanner is not None

    def _update_busy(self) -> None:
        """The line with the progress and "Cancel", and the buttons, in step with what runs."""
        scanning = self.scanner is not None
        busy = scanning or self.job is not None
        had_focus = self.cancel_btn.hasFocus()
        chosen = (UNREAD_TEXT if self.stale else NEW_FOLDER_TEXT) if self.new_folder else EMPTY_TEXT    # a folder that got files is not called empty
        self.empty.setText(READING_TEXT if scanning else chosen)
        self.scan_row.setVisible(busy)
        self.cancel_shortcut.setEnabled(busy)
        working = self.job is not None and not scanning
        self.cancel_btn.setToolTip("Stop this work (Escape)" if working else "Stop reading the folder (Escape)")
        self.progress.setAccessibleName(self._job_words if working else "Reading the study folder")
        if not busy and had_focus:
            self.open_btn.setFocus()
        self._update_buttons()
        self._fit_room()

    def _scan_done(self) -> None:
        self.scanner = None
        self._update_busy()
        root = self.info.root if self.info is not None else self.new_folder
        self.folder_label.setText(root)
        self.folder_label.setToolTip(_tip([root]) if root else "")

    def cancel(self) -> None:
        """The button "Cancel" and Escape: give up the reading or the job that runs."""
        if self.scanner is not None:
            self.cancel_scan()
        else:
            self.cancel_job()

    def cancel_scan(self) -> None:
        """Give up the reading that runs; what was shown before stays."""
        if self.scanner is None:
            return
        self.scanner.cancel()
        self._scan_done()
        added = self._said_of_added(self._pending_note)
        self._pending_note = self._select_after = None
        self.say("Reading the folder was cancelled." + self._kept_words() + added + (f"\n{self._stale_why}" if self.stale else ""))

    def _said_of_added(self, note) -> str:
        """Of a reading after adding that gave nothing: what was added must not be lost with it."""
        return f"\n{note}" if note and self.stale and self._stale_why == STALE_ADDED else ""

    def _kept_words(self) -> str:
        """Of a reading that gave nothing new: what is still on the screen."""
        if self.info is not None:
            return " The study shown is the one read before."
        if self.new_folder and not self.stale:               # one that got files since: the sentence about that follows instead
            return " The folder chosen before, which holds no data yet, is still open."
        return ""

    def _scan_progress(self, fraction: float, text: str) -> None:
        self.progress.setValue(int(round(max(0.0, min(1.0, fraction)) * 1000)))
        if text:
            self.progress_label.setText(text)

    def _scan_finished(self, info) -> None:
        folder = self.scanner.folder if self.scanner is not None else info.root
        before = self.current_participant()
        keep = (before.pid, before.day, before.folder) if before is not None else None
        if keep is None:                                    # none was shown: the one chosen the last time, if that was in this folder
            kept = self._remembered_participant(info.root)
            keep = (*kept, "") if kept is not None else None
        wanted, self._select_after = self._select_after, None
        added = wanted is not None and any((p.pid, p.day) == wanted for p in info.participants)
        if added:
            keep = (*wanted, "")                            # the first participant who got files
        self.info, self.new_folder = info, ""
        self.stale = False                                  # this reading began after the last saved change (a change stops a reading under way)
        self._scan_done()
        self._save_folder(folder)
        self.setWindowTitle(f"GazeWake - study - {os.path.basename(os.path.normpath(info.root)) or info.root}")
        self._show_study(keep)
        if added:
            self._remember_selection()                      # selected because the person added files for it
        note, self._pending_note = self._pending_note, None
        if note is not None:
            self.say(note)
        self._check_comparison(info)
        self.studyLoaded.emit(info)

    def _scan_failed(self, message: str) -> None:
        scanner = self.scanner
        folder = scanner.folder if scanner is not None else ""
        self.scanner = None
        note, self._pending_note, self._select_after = self._pending_note, None, None
        if scanner is not None and scanner.can_start:       # it holds nothing yet: not a mistake, but the start of a study
            self._show_new_folder(folder)
            self.say(f"{note} {STILL_EMPTY}" if note else NEW_FOLDER_SAID)
        else:
            self._scan_done()
            self.say(f"[!] This folder cannot be used: {folder}\n{message}{self._kept_words()}{self._said_of_added(note)}"
                     + (f"\n{self._stale_why}" if self.stale else ""))
        self.studyFailed.emit(message)

    def _show_new_folder(self, folder: str) -> None:
        """The chosen folder holds no data yet: it is shown as it is, and "Add data..." can fill it. What was shown before is put away."""
        self.close_comparison()                              # it belonged to the study shown before
        self.info, self.new_folder, self.stale = None, folder, False
        self.list.blockSignals(True)
        self.list.clear()
        self.list.blockSignals(False)
        self.stack.setCurrentWidget(self.empty)
        self.setWindowTitle(f"GazeWake - study - {os.path.basename(os.path.normpath(folder)) or folder}")
        self._scan_done()
        self._selection_changed()

    # ------------------------------------------------------------------------------------------------------------------------------ the study on screen
    def _show_study(self, keep=None) -> None:
        self.list.blockSignals(True)
        self.list.fill(self.info.participants, [study_jobs.change_lines(study_jobs.changes_in_force(self.info, p)) for p in self.info.participants])
        self.list.blockSignals(False)
        self.stack.setCurrentWidget(self.splitter)
        left = self.list.wanted_width()
        self.splitter.widget(0).setMinimumWidth(left)                        # no column of the list is ever cut
        if self.split_keeper is not None:
            self.split_keeper.flush()                                        # a drag that still waits is kept before the program sets sizes
        self.splitter.setSizes([left, max(1, self.width() - left)])
        if self.split_keeper is not None:
            self.split_keeper.apply()                                        # ... and then those that the person chose
        if self.info.participants:
            everyone = list(enumerate(self.info.participants))
            chosen = next((i for i, p in everyone if (p.pid, p.day, p.folder) == keep), None)       # the same folder, else the same number on the same day
            if chosen is None:
                chosen = next((i for i, p in everyone if keep is not None and (p.pid, p.day) == keep[:2]), 0)
            self._choosing = True                           # (a participant shown for want of the remembered one must not replace it)
            try:
                self.list.setCurrentItem(self.list.topLevelItem(chosen))
                self.list.setFocus()
            finally:
                self._choosing = False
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
        if p is not None and self._whole_day:
            self.timeline.show_whole_day()
        self._update_buttons()
        self.walk_btn.setEnabled(self.timeline.has_walk())
        self.walk_btn.setToolTip("The walk with a few minutes before and after (W, when the timeline has the focus)" if self.timeline.has_walk() else
                                 "There is no walk to show: it needs a usable GPS track.")
        self.day_btn.setEnabled(p is not None)
        self._show_findings()

    def _show_findings(self) -> None:
        self.findings.setHtml(findings_html(self.current_participant(), self.info, theme.current()))

    def _show_walk(self) -> None:
        self.timeline.show_walk()
        self._view_chosen(False)

    def _show_day(self) -> None:
        self.timeline.show_whole_day()
        self._view_chosen(True)

    # ------------------------------------------------------------------------------------------------------------------------------ what can be pressed
    def _blocked(self) -> str:
        """Why nothing can be opened, fixed, compared or exported now; "" when it can."""
        if self._closing:                                    # (a question that was on the screen may end after the window was closed)
            return "The window is closed."
        if self.info is None:
            return "Open a study folder first."
        return self._occupied()

    def _add_blocked(self) -> str:
        """Why no files can be added now; "" when they can. Unlike the rest, adding needs no study that was read: an empty folder that was chosen will do."""
        if self._closing:
            return "The window is closed."
        if self.info is None and not self.new_folder:
            return "Wait until the folder has been read." if self.scanner is not None else "Open a study folder first (for a new study, an empty folder)."
        return self._occupied()

    def _occupied(self) -> str:
        if self.scanner is not None:
            return "Wait until the folder has been read."
        if self.job is not None:
            return "Wait until the work that runs is finished, or cancel it."
        if self.add_dialog is not None:
            return ADD_OPEN
        if self.stale:
            return self._stale_why
        if self.fix_dialog is not None:
            return "Close the \"Fix time\" window first."
        if self.zone_dialog is not None:
            return ZONES_OPEN
        if self._asking:
            return "Answer the question about the export first."
        return ""

    def _update_buttons(self) -> None:
        p = self.current_participant()
        why = self._blocked()
        self.participant_btn.setEnabled(not why and p is not None and bool(p.zip_path))
        if p is not None and not p.zip_path:
            self.participant_btn.setToolTip("There is no single eye-tracker export (.zip file) for this participant, so there is nothing to open.")
        else:
            self.participant_btn.setToolTip(_tip([why or "Open this participant in the viewer (Enter)"]))
        self.fix_btn.setEnabled(not why and p is not None)
        self.fix_btn.setToolTip(_tip([why or "Move the times of a device whose clock was wrong. The files are never changed."]))
        anyone = self.info is not None and bool(self.info.participants)
        self.export_btn.setEnabled(not why and anyone)
        self.export_btn.setToolTip(_tip([why or ("Save one table of all participants, one row for each minute, as a CSV file. The study's files are never "
                                                  "changed." if anyone else "There are no participants to put into a table.")]))
        self.compare_btn.setEnabled(not why and anyone)
        self.compare_btn.setToolTip(_tip([why or ("See which values of all participants went together in the walks, in a window of its own. The study's files "
                                                   "are never changed." if anyone else "There are no participants whose values could be compared.")]))
        cannot = self._add_blocked()
        self.zone_btn.setEnabled(not cannot)
        self.zone_btn.setToolTip(_tip([cannot or "Choose the time zones of this study: the clock of the people and the zone of the air sensor. The study folder is then "
                                                 "read again. The data files are never changed."]))
        self.add_btn.setEnabled(not cannot)
        self.add_btn.setToolTip(_tip([cannot or ("Start a new study in this folder: copy downloaded files into it. Your downloads are not changed."
                                                 if self.info is None else "Copy new downloads into the study folder. Your downloads are not changed, and "
                                                 "nothing in the study is replaced.")]))

    # ------------------------------------------------------------------------------------------------------------------------------ the jobs
    def _start_job(self, work, done, failed, words: str, stopped: str, gate=None, moment: int | None = None) -> None:
        """Run `work(progress=, cancelled=)` on a worker thread, then `done(result)` or `failed(sentence)`. `words` are shown while it runs, `stopped` is said
        when it is cancelled (in the "Compare values" window too when the job is an opening for a `moment` asked for there)."""
        self._jobs = [j for j in self._jobs if j.is_running]
        job = StudyJob(work, after=self._jobs, parent=self)
        self._jobs.append(job)
        job.progress.connect(self._job_progress)
        job.finished.connect(functools.partial(self._job_ended, job, done))
        job.failed.connect(functools.partial(self._job_ended, job, failed))
        self.job, self._gate = job, gate
        self._job_words, self._job_stopped_words, self._job_moment = words, stopped, moment
        self.progress.setValue(0)
        self.progress_label.setText(words)
        self._update_busy()
        job.start()

    def _job_progress(self, fraction: float, text: str) -> None:
        if self.job is not None:
            self.progress.setValue(int(round(max(0.0, min(1.0, fraction)) * 1000)))
            self.progress_label.setText(f"{self._job_words} {text}" if text else self._job_words)

    def _job_ended(self, job, handler, payload) -> None:
        if job is not self.job:
            return
        self.job = self._gate = None
        self._update_busy()
        handler(payload)

    def cancel_job(self) -> bool:
        """Give up the job that runs. False when it cannot be stopped any more, because an export is saving its files at this moment."""
        job = self.job
        if job is None:
            return True
        if self._gate is not None and not self._gate.cancel():
            self.say(TOO_LATE)
            return False
        job.cancel()
        self.job = self._gate = None
        self._update_busy()
        self._news(self._job_stopped_words, self._job_moment)
        return True

    def end_jobs(self, timeout: float = CLOSE_WAIT_S) -> bool:
        """Stop every job and wait for its worker (an export that is saving its files saves them first). True when all workers have ended."""
        if self.job is not None:
            if self._gate is not None:
                self._gate.cancel()
            self.job.cancel()                                # nothing more is reported
            self.job = self._gate = None
            self._update_busy()
            self.say("")
        deadline = time.monotonic() + timeout
        ended = [j.wait(max(0.0, deadline - time.monotonic())) for j in self._jobs]
        self._jobs = [j for j in self._jobs if j.is_running]
        return all(ended)

    # ------------------------------------------------------------------------------------------------------------------------------ the viewer
    def open_participant(self) -> bool:
        """Open the selected participant in the viewer: the data of all participants are prepared first, then the viewer is started. False when nothing was
        started: no export, the study is not ready, or the viewer opened earlier did not close."""
        return self._open(None)

    def _open(self, moment) -> bool:
        """`open_participant`; with a `moment` (the start of a minute, UTC s) the video is moved to that minute when the viewer is there."""
        if self._opening:
            return False
        self._opening = True
        try:
            return self._open_selected(moment)
        finally:
            self._opening = False

    def _open_selected(self, moment) -> bool:
        p = self.current_participant()
        if p is None:
            return False
        label = f"{p.pid} - {day_text(p.day)}"
        if not p.zip_path:
            self._news(f"[!] {label} cannot be opened: there is no single eye-tracker export (.zip file) for this participant.", moment)
            return False
        if self._blocked():
            if self.stale and self.scanner is None and self.add_dialog is None:
                self._news(self._stale_why, moment)
            return False
        info = self.info
        try:
            zone, zone_note = data.resolve_time_zone(info.settings.local_tz)
        except data.TimeZoneProblem as e:
            self._news(f"[!] {label} cannot be opened. {e}", moment)
            return False
        if not self.close_viewer():
            self._news(f"The viewer window that is open did not close, so {label} was not opened.", moment)
            return False
        if self.info is not info or self._blocked():          # a question of the closing viewer ran the program's events
            if moment is not None:
                self._tell_comparison(f"{NOT_SHOWN} {self._blocked()}".rstrip())
            return False
        context = _Opening(info, p, label, zone, zone_note, tuple(study_jobs.changes_in_force(info, p)), moment)
        prepare = self._prepare if self._prepare is not None else study_jobs.prepare_participant
        self._news(f"Opening {label}...", moment)
        self._start_job(functools.partial(_stamped, prepare, info, p), functools.partial(self._prepared, context),
                        functools.partial(self._prepare_failed, context), study_jobs.PREPARING, f"Opening {label} was cancelled.", moment=moment)
        return True

    def _prepare_failed(self, context: _Opening, message: str) -> None:
        self._prepared(context, study_jobs.Prepared(failure=message))

    def _prepared(self, context: _Opening, prepared) -> None:
        """The data are prepared (or could not be): start the viewer, or say why not."""
        if self.info is not context.info or self.stale:
            if context.moment is not None:
                self._tell_comparison(f"{NOT_SHOWN} The study changed meanwhile.")
            return
        if prepared.outdated:
            what = f"{context.label} was not opened."
            self._read_after_outside_change(what)
            if context.moment is not None:
                self._tell_comparison(f"[?] {what} {study_jobs.CHANGED_ELSEWHERE}")
            return
        if prepared.failure and context.changes:
            self._news(study_jobs.refused_sentence(context.label, prepared.failure), context.moment)
            return
        if not prepared.failure:
            self._compare_against(prepared.stamp)             # files that changed meanwhile: the numbers compared are then old ones
        self._opening = True
        try:
            self._launch(context, prepared)
        finally:
            self._opening = False

    def _launch(self, context: _Opening, prepared) -> bool:
        p, label = context.participant, context.label
        database = prepared.viewer_database
        if prepared.failure:                                  # no time change in force: as before, with the older database of the study
            database = context.info.database_path or data.find_database(p.zip_path)
        options = {"label": label, "db_path": database, "tz": context.zone}
        if context.zone_note:
            options["tz_note"] = context.zone_note
        if self.annotations_dir is not None:
            options["annotations_dir"] = self.annotations_dir
        if not self.close_viewer():
            self._news(f"The viewer window that is open did not close, so {label} was not opened.", context.moment)
            return False
        self._serial += 1
        serial = self._serial
        try:
            launcher = self._launcher_factory(self.thememgr, p.zip_path, settings_path=self.settings_path, player_kind=self.player_kind,
                                              marks_dir=self.annotations_dir, **options)
            launcher.ready.connect(functools.partial(self._viewer_ready, serial, context, prepared, database))
            launcher.failed.connect(functools.partial(self._viewer_failed, serial, context))
            launcher.abandoned.connect(functools.partial(self._viewer_abandoned, serial, context))
            self.launcher = launcher
            self._loading, self._loading_moment = serial, context.moment
            self._news(f"Opening {label} in the viewer...", context.moment)
            launcher.start()
        except Exception as e:                               # noqa: BLE001 - a viewer that cannot be made must be said, not end as nothing
            self._loading = None
            self._news(f"[!] {label} could not be opened. {e}", context.moment)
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
        self.launcher = self._loading = self._shown = None
        return True

    @staticmethod
    def _still_loading(launcher) -> bool:
        try:
            return bool(launcher.load_window.loader.is_running)
        except (AttributeError, RuntimeError):
            return False

    def viewer_is_open(self) -> bool:
        """Is a participant shown in a viewer window that this window opened?"""
        window = getattr(self.launcher, "window", None)
        try:
            return window is not None and window.isVisible()
        except RuntimeError:
            return False

    def _viewer_ready(self, serial: int, context: _Opening, prepared, database, window) -> None:
        if serial != self._serial or self.launcher is None:  # an earlier viewer that was given up and finished after all
            window.close()
            window.deleteLater()
            return
        self._loading = None
        label, gpx_path = context.label, context.participant.gpx_path
        shifts = _shifts_shown(window, self.annotations_dir)
        if prepared.failure:
            if gpx_path:
                window.open_gpx(gpx_path)
            text = study_jobs.opened_without(label, prepared.failure, database is not None, gpx_path)
            self._opened(window, context, study_jobs.with_viewer_shifts(text, shifts, bool(context.changes)))
            return                                            # (without the prepared data: a moment asked for later opens the participant again)
        link = study_jobs.link_of(prepared.database, _recording_of(window), context.participant)      # the viewer's own lookup, with its recording
        if database is None and link.linked:                 # (only when the export changed meanwhile) the viewer was not given the data
            link = study_jobs.Link(why="the viewer was opened without the prepared data")
        if database is not None and link.withhold:           # (the same) the viewer holds data that are not this participant's
            self.close_viewer()
            self._news(f"[!] {label} was closed again, because the viewer would not have shown this participant's own data: {link.why}. Please open it again.",
                       context.moment)
            return
        use_gpx, text = study_jobs.after_opening(label, link, context.changes, gpx_path, shifts)
        if use_gpx:
            window.open_gpx(gpx_path)
        elif link.linked and link.route and getattr(getattr(window, "rec", None), "route", None) is None:
            text = (f"[!] {label} is open in the viewer window, but without a route: the viewer could not take it from the prepared data. The notes of the "
                    "viewer say why.")
        self._shown = _Shown(self.launcher, _who(context.participant), prepared.stamp)
        self._opened(window, context, text)

    def _opened(self, window, context: _Opening, text: str) -> None:
        """The viewer of an opening is there: move its video to the minute that was asked for, if one was, and say what it shows."""
        if context.moment is not None:
            text = self._show_minute(window, context.moment, text, context.info.settings.local_tz)
        self._tell_opened(window, text, context.moment)

    def _tell_opened(self, window, text: str, moment=None) -> None:
        """Say what the viewer that was just opened shows; a sentence marked "[?]" or "[!]" also on the viewer itself."""
        self._news(text, moment)
        if text.startswith("["):
            try:
                self._notice(window, text)
            except Exception:                                # noqa: BLE001 - the sentence stands in the study window all the same
                traceback.print_exc()

    def _viewer_failed(self, serial: int, context: _Opening, message: str) -> None:
        if serial == self._serial:
            self._loading = None
            self._news(f"[!] {context.label} could not be opened. {message}", context.moment)

    def _viewer_abandoned(self, serial: int, context: _Opening) -> None:
        if serial == self._serial:
            self._loading = None
            self._news(f"Opening {context.label} was cancelled.", context.moment)

    # ------------------------------------------------------------------------------------------------------------------------------ compare values
    def compare_values(self) -> bool:
        """The button "Compare values...": the data of all participants are prepared on a worker thread, then the "Compare values" window shows them. False
        when nothing was started."""
        if self._blocked() or not self.info.participants:
            return False
        info = self.info
        work = self._compare if self._compare is not None else study_jobs.prepare_comparison
        self.say("")
        self._start_job(functools.partial(work, info), functools.partial(self._compared, info), self._compare_failed, study_jobs.COMPARING, COMPARE_CANCELLED)
        return True

    def _compared(self, info, found) -> None:
        """The table is there: show it, in the window that is open already if there is one (what was chosen in it stays)."""
        if info is not self.info or self.stale:
            return
        if not study_jobs.changes_are_current(info):         # saved after the last look of the worker
            self._read_after_outside_change(NOT_COMPARED)
            return
        try:
            if self.comparison is None:
                from .study_compare import CompareWindow     # the pictures are loaded when they are first asked for
                # made empty and filled afterwards: a Qt window whose making fails half-way can end the whole program when it quits
                self.comparison = CompareWindow(StudyTable(), self.thememgr, ui_memory=self.ui_memory)
                self.comparison.moment_requested.connect(self.show_moment)
            self.comparison.set_table(found.table, names=found.names, info=info)
        except Exception as e:                               # noqa: BLE001 - said, not lost
            traceback.print_exc()
            self.close_comparison()                          # a window that shows half of the new numbers must not stay
            self.say(f"[!] The \"Compare values\" window could not be shown ({type(e).__name__}).")
            return
        self._compare_stamp, self._compare_root = found.stamp, info.root
        _bring_up(self.comparison)

    def _compare_failed(self, message: str) -> None:
        if message == study_jobs.CHANGED_ELSEWHERE:
            self._read_after_outside_change(NOT_COMPARED)
            return
        self.say(f"[!] The values could not be compared. {message}")

    def _tell_comparison(self, text: str) -> None:
        if self.comparison is not None:
            self.comparison.show_message(text)

    def _news(self, text: str, moment=None) -> None:
        """`say`; what concerns a `moment` that was asked for in the "Compare values" window is said there too."""
        self.say(text)
        if moment is not None:
            self._tell_comparison(text)

    def _compare_against(self, stamp) -> None:
        """Mark the numbers that are compared as old when `stamp` is not that of the data they were worked out from (or is not known)."""
        view = self.comparison
        if view is not None and not view.is_out_of_date and (stamp is None or stamp != self._compare_stamp):
            view.mark_out_of_date(OUTDATED_DATA)

    def _check_comparison(self, info) -> None:
        """After a reading of the folder: the numbers of another study are closed away; numbers of data that are not those read now are marked as old."""
        if self.comparison is None:
            return
        if os.path.normcase(os.path.normpath(info.root)) != os.path.normcase(os.path.normpath(self._compare_root)):
            self.close_comparison()
        elif not self.comparison.is_out_of_date:
            self._compare_against(study_jobs.data_stamp(info))

    def close_comparison(self) -> None:
        """Close the "Compare values" window and let it go. Nothing can be saved from it any more, also not by a save dialog of it that is still open."""
        view, self.comparison = self.comparison, None
        self._compare_stamp = self._compare_root = None
        if view is not None:
            view.mark_out_of_date()
            view.close()
            if not view.findChildren(QDialog):               # a window with a dialog of its own that still runs is not deleted under its feet
                view.deleteLater()

    # ------------------------------------------------------------------------------------------------------------------------------ one moment in the video
    def show_moment(self, pid: str, minute_s) -> bool:
        """"Show this moment in the video" of the "Compare values" window: show the minute that begins at `minute_s` (UTC s) in the video of participant `pid`.
        A viewer that is open for this participant with the same data is used; else the participant is opened as with "Open participant", and the video is moved
        when the viewer is there. False when nothing was shown or started; the "Compare values" window says why."""
        view = self.comparison
        if view is None or view.is_out_of_date:
            return False
        why = "A participant is being opened at this moment." if self._opening else self._blocked()
        if why:
            view.show_message(f"{NOT_SHOWN} {why}")
            return False
        if not study_jobs.changes_are_current(self.info):
            self._read_after_outside_change(NOT_SHOWN)
            view.show_message(f"[?] {NOT_SHOWN} {study_jobs.CHANGED_ELSEWHERE}")
            return False
        day = next((t.day for t in view.table.participants if t.pid == pid), None)           # a number used twice: the table holds one of the two
        index = next((i for i, p in enumerate(self.info.participants) if (p.pid, p.day) == (pid, day)), None)
        if index is None:
            view.show_message(f"{NOT_SHOWN} {pid} is not among the participants of the study as it was read last.")
            return False
        self.list.setCurrentItem(self.list.topLevelItem(index))
        p = self.info.participants[index]
        minute_s = int(minute_s)
        shown = self._shown
        if (shown is None or shown.launcher is not self.launcher or shown.participant != _who(p) or shown.stamp is None
                or shown.stamp != self._compare_stamp or not self.viewer_is_open()):
            return self._open(minute_s)
        stamp = study_jobs.data_stamp(self.info)
        if stamp != shown.stamp:                             # files changed since the viewer was opened: it shows earlier data
            self._compare_against(stamp)                     # ... and so do the numbers compared
            return self._open(minute_s)
        window = self.launcher.window
        text = self._show_minute(window, minute_s, f"{p.pid} - {day_text(p.day)} is open in the viewer window.", self.info.settings.local_tz)
        self._tell_opened(window, text, minute_s)
        return True

    def _show_minute(self, window, minute_s: int, opened: str, local_tz: str) -> str:
        """Move the video of this viewer window to the start of the minute (with the viewer's own seek) and bring the window to the front. Gives back `opened`
        with the sentence about what the video shows; its clock times are those of the time zone local_tz (of the study that the moment was asked from)."""
        clock = LocalClock(local_tz)

        def to_the_second(t: float) -> str:
            at = clock.local(t)
            return f"{at.hour:02d}:{at.minute:02d}:{at.second:02d}"
        minute = clock.hhmm(minute_s)
        try:
            rec = window.rec                                  # the viewer's own start of the recording: it can be its first picture, not what info.json says
            ms, where = study_jobs.place_in_video(minute_s, rec.start_ns, rec.duration_ms)
            window.ctl.pause()                                # the moment stays on the screen until the person plays on
            window.ctl.seek_time(ms)
            _bring_up(window)
            begins = rec.start_ns / 1e9
            sentence = study_jobs.moment_sentence(where, minute, to_the_second(begins), to_the_second(begins + rec.duration_ms / 1e3), format_time(ms, 0))
        except Exception as e:                               # noqa: BLE001 - the viewer is open all the same: say that it was not moved
            traceback.print_exc()
            return study_jobs.with_moment(opened, study_jobs.not_moved_sentence(minute, type(e).__name__), "[!]")
        return study_jobs.with_moment(opened, sentence, "[?]" if where in study_jobs.OUTSIDE else "")

    # ------------------------------------------------------------------------------------------------------------------------------ fix time
    def fix_time(self) -> bool:
        """The button "Fix time..." for the selected participant. False when the dialog was not opened."""
        p = self.current_participant()
        if p is None or self._blocked():
            return False
        if not study_jobs.changes_are_current(self.info):
            self._read_after_outside_change("\"Fix time\" was not opened.")
            return False
        try:
            dialog = self._fix_factory(self.info, p, self)
        except Exception as e:                               # noqa: BLE001 - said, not lost
            self.say(f"[!] The \"Fix time\" window could not be opened ({type(e).__name__}).")
            return False
        self.fix_dialog = dialog
        self._fix_changed_something = self._stopped_viewer = False
        dialog.changed.connect(self._fix_changed)
        dialog.finished.connect(functools.partial(self._fix_finished, dialog))
        self._update_buttons()
        dialog.open()
        return True

    def _fix_changed(self) -> None:
        """A change was saved or taken back: what was read before is out of date from this moment."""
        self.stale, self._stale_why = True, STALE_TEXT
        self._fix_changed_something = True
        if self.comparison is not None:
            self.comparison.mark_out_of_date()
        if self.scanner is not None:                         # a reading under way may not know the change
            self.scanner.cancel()
            self._scan_done()
        if self._stop_loading_viewer(STOPPED_OPENING):       # a viewer that still loads was prepared without the change
            self._stopped_viewer = True
        self._update_buttons()

    def _stop_loading_viewer(self, why: str) -> bool:
        """Stop a viewer that still loads, because it would show what is out of date now; `why` is said where a moment was asked for. True when one was
        stopped."""
        if self._loading is None:
            return False
        self._serial += 1                                    # whatever it reports from now on is not meant any more
        if not self.close_viewer():
            return False
        if self._loading_moment is not None:
            self._tell_comparison(why)
        return True

    def _read_after_outside_change(self, what: str) -> None:
        """The saved changes are not those of the study shown (study_jobs.CHANGED_ELSEWHERE): nothing is opened, fixed, compared or exported until the folder has
        been read again, which starts now. `what` says what was therefore not done."""
        self.stale, self._stale_why = True, STALE_TEXT
        if self.comparison is not None:
            self.comparison.mark_out_of_date(OUTDATED_OUTSIDE)
        again = f" {OPEN_AGAIN}" if self.viewer_is_open() else ""
        news = f"[?] {what} {study_jobs.CHANGED_ELSEWHERE}"
        self.open_folder(self.info.root)
        self._pending_note = f"{news} The study folder has now been read again: please try once more.{again}"
        self.say(f"{news} The study folder is being read again.{again}")

    def _fix_finished(self, dialog, _result: int = 0) -> None:
        if dialog is not self.fix_dialog:
            return
        self.fix_dialog = None
        dialog.deleteLater()
        if not self._fix_changed_something or self._closing:
            self._update_buttons()
            return
        note = STOPPED_OPENING if self._stopped_viewer else OPEN_AGAIN if self.viewer_is_open() else ""
        self.open_folder(self.info.root)                     # only now that the dialog reads no more: one reading at a time
        self._pending_note = note
        self.say(f"Reading the study folder again, so that your change is used. {note}".rstrip())

    # ------------------------------------------------------------------------------------------------------------------------------ time zones
    def _zones_pressed(self, _checked: bool = False) -> None:
        self.time_zones()

    def time_zones(self) -> bool:
        """The button "Time zones...": open the dialog for the study that is shown, or for the chosen folder that holds no data yet. False when it was not opened."""
        if self._add_blocked():
            return False
        info = self.info
        folder = info.root if info is not None else self.new_folder
        try:
            dialog = self._zone_factory(folder, info.data_folder if info is not None else folder, self)
        except Exception as e:                               # noqa: BLE001 - said, not lost
            traceback.print_exc()
            self.say(f"[!] The \"Time zones\" window could not be opened ({type(e).__name__}).")
            return False
        self.zone_dialog, self._zone_folder = dialog, folder
        self._zones_saved = self._zones_stopped_viewer = False
        dialog.changed.connect(self._zones_changed)
        dialog.finished.connect(functools.partial(self._zones_finished, dialog))
        self._update_buttons()
        dialog.open()
        return True

    def _zones_changed(self) -> None:
        """The zones were saved: what was read before was read with the earlier ones, so it is out of date from this moment (a folder that holds no data yet shows
        nothing that depends on them)."""
        if self.zone_dialog is None:
            return
        self._zones_saved = True
        if self.info is not None:
            self.stale, self._stale_why = True, STALE_ZONES
            if self.comparison is not None:
                self.comparison.mark_out_of_date(OUTDATED_ZONES)
            if self.scanner is not None:                     # a reading under way may not know the change
                self.scanner.cancel()
                self._scan_done()
            self._zones_stopped_viewer = self._stop_loading_viewer(STOPPED_ZONES)
        self._update_buttons()

    def _zones_finished(self, dialog, _result: int = 0) -> None:
        """The dialog was closed. When it saved the zones, the folder is read again: only now, one reading at a time."""
        if dialog is not self.zone_dialog:
            return
        self.zone_dialog = None
        dialog.deleteLater()
        if not self._zones_saved:
            self._update_buttons()
            return
        if self._closing:                                    # nothing is read now: should the window be shown again, it says why everything waits
            self._update_busy()
            if self.info is not None:
                self.say(STALE_ZONES)
            return
        note = STOPPED_ZONES if self._zones_stopped_viewer else OPEN_AGAIN if self.viewer_is_open() else ""
        self.open_folder(self._zone_folder)
        self._pending_note = f"{ZONES_SAVED} {note}".strip()
        self.say(f"{ZONES_SAVED} Reading the study folder again, so that they are used. {note}".rstrip())

    # ------------------------------------------------------------------------------------------------------------------------------ export
    def export_table(self) -> bool:
        """The button "Export table...": ask for which program and where to (and whether to replace files that are there already), then prepare the data and
        save the table on a worker thread. False when nothing was started."""
        if self._blocked() or not self.info.participants:
            return False
        from . import study_exportui
        info = self.info
        self._asking = True
        self._update_buttons()
        try:
            last = self.ui_memory.get_choice(KIND_MEMORY, EXPORT_KINDS)
            style = self._choose_style(self, study_exportui.excel_preferred() if last is None else last == "excel")
            if not style:
                return False
            if style in EXPORT_KINDS:
                self.ui_memory.put(KIND_MEMORY, style)
            path = self._choose_save(self, study_exportui.start_path(info.root, self.ui_memory.folder(EXPORT_FOLDER)))
            if not path:
                return False
            self.ui_memory.remember_folder(EXPORT_FOLDER, path)
            replace = study_exportui.agree_to_replace(self, path, info, self._ask_replace)     # asked now, not after the long preparation
            if replace is None:
                self.say(EXPORT_NOT_REPLACED)
                return False
        finally:
            self._asking = False
            self._update_buttons()
        if self.info is not info or self._blocked():
            self.say("The table was not exported, because the study changed meanwhile. Please press \"Export table...\" again.")
            return False
        export = self._export if self._export is not None else study_jobs.export_table
        gate = study_jobs.Gate()
        agreed = {"replace": replace} if replace else {}
        self.say("")
        self._start_job(functools.partial(export, info, path, style, gate=gate, **agreed), self._exported, self._export_failed, study_jobs.EXPORTING,
                        EXPORT_CANCELLED, gate)
        return True

    def _exported(self, result) -> None:
        table, notes = result
        self.say(f"The table was saved: {table}\nThe notes about it were saved beside it: {notes}\nThe files of the study were not changed.")

    def _export_failed(self, message: str) -> None:
        if message == study_jobs.CHANGED_ELSEWHERE:
            self._read_after_outside_change("The table was not exported.")
            return
        self.say(f"[!] The table could not be exported. {message}")

    # ------------------------------------------------------------------------------------------------------------------------------ add data
    def _add_pressed(self, _checked: bool = False) -> None:
        self.add_data()

    def add_data(self, paths=()) -> bool:
        """The button "Add data...", and files dropped on the window (`paths`, looked at straight away): open the "Add data" dialog for the study folder that is
        shown, or for the chosen folder that holds no data yet. False when it was not opened."""
        paths = list(paths)
        why = self._add_blocked()
        if why:
            if paths:
                self.say(f"[!] Nothing was added. {why}")
            return False
        info = self.info
        if info is not None and not study_jobs.changes_are_current(info):
            self._read_after_outside_change("\"Add data\" was not opened.")
            return False
        folder = info.root if info is not None else self.new_folder
        try:
            dialog = self._add_factory(folder, info, self, paths)
        except Exception as e:                               # noqa: BLE001 - said, not lost
            traceback.print_exc()
            self.say(f"[!] The \"Add data\" window could not be opened ({type(e).__name__}).")
            return False
        self.add_dialog, self._add_folder, self._add_reports = dialog, folder, []
        self._add_began = self._add_marked = self._add_stopped_viewer = False
        dialog.adding.connect(functools.partial(self._add_begins, dialog))
        dialog.added.connect(functools.partial(self._add_added, dialog))
        dialog.finished.connect(functools.partial(self._add_finished, dialog))
        self._update_buttons()
        dialog.open()
        return True

    def _add_begins(self, dialog) -> None:
        """Files are about to be copied into the study folder: from this moment what was read before counts as out of date."""
        if dialog is not self.add_dialog or self._add_began:
            return
        self._add_began = True
        self.stale, self._stale_why = True, STALE_ADDED
        view = self.comparison
        if view is not None and not view.is_out_of_date:     # one that is marked already keeps its reason
            view.mark_out_of_date(OUTDATED_ADDING)
            self._add_marked = True
        self._add_stopped_viewer = self._stop_loading_viewer(STOPPED_ADDING)
        self._update_buttons()

    def _add_added(self, dialog, report) -> None:
        """A copy added files (`report`), or broke off, so that it is not known what it added (None)."""
        if dialog is not self.add_dialog:
            return
        self._add_begins(dialog)
        self._add_reports.append(report)
        if self._add_marked and self.comparison is not None:
            self.comparison.mark_out_of_date(OUTDATED_ADDED)

    def _add_finished(self, dialog, _result: int = 0) -> None:
        """The dialog was closed. When it changed the study folder, the folder is read again: only now, because until now the dialog may read it itself."""
        if dialog is not self.add_dialog:
            return
        self.add_dialog = None
        dialog.deleteLater()
        reports = self._add_reports
        if not reports and not getattr(dialog, "changed_files", False):
            if self._add_began:                              # a copy began and added nothing: the study is as it was (a comparison stays marked)
                self.stale = False
                if self._add_stopped_viewer:
                    self.say(STOPPED_ADDING)
            self._update_buttons()
            return
        self.stale, self._stale_why = True, STALE_ADDED
        if self._closing:                                    # nothing is read now: should the window be shown again, it says why everything waits
            self._update_busy()
            self.say(STALE_ADDED)
            return
        said = _added_words(reports)
        note = STOPPED_ADDING if self._add_stopped_viewer else OPEN_AGAIN if self.viewer_is_open() else ""
        wanted = next((r.participants[0] for r in reports if r is not None and r.participants), None)
        self.open_folder(self._add_folder)
        self._pending_note = f"{said} {note}".strip()
        self._select_after = wanted
        self.say(f"{said} Reading the study folder again, so that this is shown. {note}".rstrip())

    # ------------------------------------------------------------------------------------------------------------------------------ dropped files
    def _take_drag(self, ev) -> bool:
        """Files that are dragged onto the window are taken as a copy only (study_adddialog.accept_as_copy). Also when nothing can be added now: the drop
        then says why."""
        if self._closing:
            ev.ignore()
            return False
        from .study_adddialog import accept_as_copy
        return accept_as_copy(ev)

    def dragEnterEvent(self, ev) -> None:
        self._take_drag(ev)

    def dragMoveEvent(self, ev) -> None:
        self._take_drag(ev)

    def dropEvent(self, ev) -> None:
        if self._take_drag(ev):
            from .study_adddialog import dropped_paths
            self.drop_files(dropped_paths(ev.mimeData()))

    def drop_files(self, paths) -> bool:
        """Files and folders dropped on the window (their paths, or the addresses of what is not a file of this PC) go to the "Add data" dialog; what cannot be
        done is said. A dropped folder never chooses the study. True when they went to the dialog."""
        paths = [str(p) for p in paths]
        if not paths:
            return False
        if self.add_dialog is not None:
            taken = bool(self.add_dialog.add_paths(paths))
            if not taken:
                self.say(DROP_BUSY)
            return taken
        if all("://" in p or localpath.is_network_path(p) for p in paths):       # judged from the text: a network is never asked
            self.say(DROP_REFUSED)
            return False
        if self.info is None and not self.new_folder and self.scanner is None:
            self.say(DROP_NEEDS_FOLDER)
            return False
        return self.add_data(paths)

    # ------------------------------------------------------------------------------------------------------------------------------ closing
    def showEvent(self, ev) -> None:
        self._closing = False
        self._update_buttons()                               # a dialog that was closed with the window left them as of a closed window
        super().showEvent(ev)

    def closeEvent(self, ev) -> None:
        """Closes the "Add data", "Fix time" and "Time zones" dialogs and the "Compare values" window, stops a job and a reading, and waits for the job and for a copy. An
        open viewer is left as it is: the program ends when its last window is closed."""
        self._closing = True
        if self.add_dialog is not None:
            self.add_dialog.reject()                         # it stops its work and waits for it; an unfinished file is removed
        if self.fix_dialog is not None:
            self.fix_dialog.reject()
        if self.zone_dialog is not None:
            self.zone_dialog.reject()
        self.end_jobs()
        self.cancel_scan()
        self.close_comparison()
        super().closeEvent(ev)
