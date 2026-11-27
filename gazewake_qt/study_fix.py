""""Fix time": the dialog in which a person moves the times of one device (the phone GPS or the wristband of one participant, or the air sensor file of a
day), looks at what that changes before anything is saved, and takes saved changes back. The data files of a study are never changed: a change is a record in
<study folder>/_gazewake/corrections.json (study_corrections.py), and nothing is saved or taken back without the person pressing a button.

    dialog = FixTimeDialog(info, participant, parent)        # the study_model.StudyInfo as just read, and one of its participants
    dialog.changed.connect(read_the_study_again)             # emitted after each change that was saved or taken back
    dialog.exec()                                            # a dialog is used once: make a new one each time

`changed` carries nothing; `pid` and `day` say which participant the dialog is about, `busy` whether a check or a reading is under way. The dialog reads the
study again itself after a change, to show the new state. `shutdown()` stops its readings (closing the dialog does that).

THE PREVIEW. Shortly after the boxes stop changing, the whole study is read once more on a worker thread with the change as an unsaved `preview`
(study_scan.scan_study); an older reading is given up. "Save change" can only be pressed when the reading of exactly the values on screen has arrived: every
change of a value takes that away at once.

The size of the dialog is there the next time (`ui_memory`, taken from the parent). What is typed or chosen in it and not saved is not kept: it starts afresh.

Keyboard: Tab and Shift+Tab move, the arrow keys choose a device or "later" / "earlier", Space or Enter presses the button that has the focus, Escape closes.
Enter in a box never saves anything. Keys pressed here never reach the viewer.

For tests: the keyword arguments `scan(folder, progress=, cancelled=, preview=)`, `add(root, source, day, pid, shift_s, reason)`, `remove(root, id)` and
`confirm(parent, question, details) -> bool` replace study_scan.scan_study, study_corrections.add and .remove and the question before taking a change back;
`debounce_ms` is the wait after the last change of the boxes.
"""
from __future__ import annotations

import calendar
import dataclasses
import functools
import html
import os
import time

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QRadioButton,
                               QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QTextBrowser, QVBoxLayout, QWidget)

from . import icons, screens, study_corrections, theme
from .study_model import CORRECTABLE, SEVERITIES, SOURCE_NAMES, Correction, StudyError
from .study_timeline import LocalClock, StudyTimeline, day_text, shift_text
from .ui_memory import keep_window

__all__ = ["FixTimeDialog", "devices_of", "preferred_device", "suggested_shift", "changes_of", "day_people", "common_view", "check_html", "DEBOUNCE_MS",
           "INTRO", "EYE_SENTENCE", "REASON_EXAMPLE", "NO_PROBLEM"]

DEBOUNCE_MS = 400                                      # the preview starts this long after the boxes stopped changing
CLOSE_WAIT_S = 30.0                                    # closing waits at most this long for a reading to stop (it stops between two files)
DEFAULT_SIZE = (1120, 720)
MIN_SIZE = (860, 400)                                  # both halves scroll when the window is lower than they need
LEFT_W = 350
INTRO = "Moving a device's times never changes its files. You can take a change back at any time."
EYE_SENTENCE = ("The eye tracker is not listed: its times belong to the video and are the reference, so when it and the GPS track disagree, you move the GPS "
                "track.")
REASON_EXAMPLE = "for example: the phone was set to another time zone"
NO_PROBLEM = "The data check finds no problem."
GONE = "This participant is no longer found in the study folder."
PREVIEW_ID = "0" * 16                                  # the identifying number of a change that is only looked at
PREVIEW_REASON = "not saved yet"
_SUGGESTING = {"gps": ("GPS_SHIFT",), "wrist": ("WRIST_LITTLE",), "air": ("AIR_CLOCK", "AIR_LITTLE")}       # the findings whose shift can be taken over
_RADIO_NAMES = {"gps": "Phone GPS", "wrist": "Wristband", "air": "Air sensor file"}
_SIGNS = {"problem": ("!", "Problem"), "check": ("?", "Please check"), "note": ("i", "Note")}


# ---------------------------------------------------------------------------------------------------------------------------------- what the dialog shows
def day_people(info, day: str) -> list:
    """The participant numbers of a day, each once, in the order of the study: the air sensor's one file of the day serves all of them."""
    return list(dict.fromkeys(p.pid for p in info.participants if p.day == day))


def changes_of(info, participant, source: str) -> list:
    """The changes in force that move this device for this participant (the air sensor: for everyone of the day), oldest first."""
    found = [c for c in info.corrections
             if c.removed_utc is None and c.source == source and c.day == participant.day and (source == "air" or c.pid == participant.pid)]
    return sorted(found, key=lambda c: c.made_utc)


def devices_of(info, participant) -> list:
    """The devices that can be chosen: those with data that were read, and those with a change in force (so that it can be taken back). Never the eye
    tracker."""
    out = []
    for source in CORRECTABLE:
        found = participant.sources.get(source)
        has_data = found is not None and bool(found.files) and (bool(found.spans) or found.status != "problem")
        if has_data or changes_of(info, participant, source):
            out.append(source)
    return out


def preferred_device(info, participant, devices: list) -> str | None:
    """The device chosen at the start: that of the first finding with a suggested shift (the eye recording's means the GPS track, which is what is moved);
    else the first with a change in force; else the first."""
    for finding in participant.findings:
        if finding.suggestion_s:
            source = "gps" if finding.source == "eye" else finding.source
            if source in devices:
                return source
    return next((s for s in devices if changes_of(info, participant, s)), devices[0] if devices else None)


def suggested_shift(info, participant, source: str) -> int | None:
    """The shift in seconds (+ later) that the data check suggests for a device, or None. The air sensor's clock is judged from all walks of a day, so that
    suggestion counts also when it is written at another participant who shares the file."""
    others = [p for p in info.participants if p.day == participant.day and p is not participant]
    for code in _SUGGESTING.get(source, ()):
        for person in [participant] + (others if code == "AIR_CLOCK" else []):
            for finding in person.findings:
                if finding.code == code and finding.suggestion_s:
                    return finding.suggestion_s
    return None


def common_view(participants, source: str | None, pad_s: float):
    """(start, end) that holds the walk, the eye recording and the stretches of the device `source` of every one of `participants` (as it is now, and with
    the change), with `pad_s` around them; None when there is none of these."""
    spans = []
    for p in participants:
        if p.walk is not None:
            spans.append(p.walk)
        for name in ("eye", source):
            found = p.sources.get(name)
            if found is not None:
                spans.extend(found.spans)
    if not spans:
        return None
    return float(min(s.start_s for s in spans) - pad_s), float(max(s.end_s for s in spans) + pad_s)


def drawn(participant):
    """The participant as the timelines of the dialog draw it: without a suggested shift of the eye tracker. It is never moved, so a striped "if shifted" bar on
    its lane would offer what cannot be done (the GPS track's own suggestion stays, and so does everything the data check says in words)."""
    findings = [dataclasses.replace(f, suggestion_s=None) if f.source == "eye" and f.suggestion_s else f for f in participant.findings]
    return dataclasses.replace(participant, findings=findings)


def check_html(participants, tokens: theme.Tokens, heading: str, named: bool = False) -> str:
    """What the data check says about the participants, as a short text. The notes about changes themselves (code CORRECTED) are left out; `named` writes each
    participant's number above their findings."""
    colours = {"problem": tokens.lane_blink, "check": tokens.lane_saccade, "note": tokens.series[5]}
    parts = [f"<p style=\"margin:0 0 6px 0\"><b>{html.escape(heading)}</b></p>"]
    for p in participants:
        shown = sorted((f for f in p.findings if f.code != "CORRECTED"), key=lambda f: SEVERITIES.index(f.severity))
        if named:
            parts.append(f"<p style=\"margin:4px 0 2px 0\"><b>{html.escape(p.pid)}</b></p>")
        if all(f.severity == "note" for f in shown):
            parts.append(f"<p style=\"margin:0 0 6px 0\">{NO_PROBLEM}</p>")
        for f in shown:
            sign, word = _SIGNS[f.severity]
            where = f"{html.escape(SOURCE_NAMES[f.source])}: " if f.source in SOURCE_NAMES else ""
            parts.append(f"<p style=\"margin:0 0 6px 0\"><span style=\"color:{colours[f.severity]}; font-weight:700\">[{sign}]</span> <b>{word}.</b> "
                         f"{where}{html.escape(f.text)}</p>")
    return "".join(parts)


def _device_words(source: str, day: str) -> str:
    """"the phone GPS times", "the air sensor times of 4 Mar 2031"."""
    words = f"the {study_corrections.DEVICE_WORDS[source]} times"
    return f"{words} of {day_text(day)}" if source == "air" else words


def _listed(names: list, per_line: int = 6) -> str:
    return ",\n".join(", ".join(names[i:i + per_line]) for i in range(0, len(names), per_line))


def _now_utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _default_scan(folder, progress=None, cancelled=None, preview=()):
    from .study_scan import scan_study                 # imported on the worker thread, when a study is read for the first time
    return scan_study(folder, progress=progress, cancelled=cancelled, preview=preview)


def _ask_take_back(parent: QWidget, question: str, details: str) -> bool:
    """The question before a change is taken back. Keeping it is what Enter and Escape do."""
    box = QMessageBox(parent)
    box.setWindowTitle("Take back a change")
    box.setIcon(QMessageBox.Icon.Question)
    box.setTextFormat(Qt.TextFormat.PlainText)         # the reason is the person's own words
    box.setText(f"{question}\n\n{details}")
    take = box.addButton("Take back", QMessageBox.ButtonRole.AcceptRole)
    keep = box.addButton("Keep it", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(keep)
    box.setEscapeButton(keep)
    box.exec()
    try:
        chosen = box.clickedButton() is take
        box.deleteLater()
    except RuntimeError:                               # the windows were closed and deleted while the question was on the screen
        return False
    return chosen


# ---------------------------------------------------------------------------------------------------------------------------------- small widgets
class _Button(QPushButton):
    """A button that Enter presses only while it has the focus itself. No button of the dialog is a "default" one, so Enter in a box presses nothing."""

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


def _label(text: str = "", role: str | None = None, wrap: bool = True) -> QLabel:
    """A label that shows its text as it is (reasons are the person's own words)."""
    out = QLabel(text)
    out.setTextFormat(Qt.TextFormat.PlainText)
    out.setWordWrap(wrap)
    if role:
        out.setProperty("role", role)
    return out


def _column(parent: QWidget | None = None, spacing: int = theme.SPACING[0]) -> tuple:
    box = QWidget(parent)
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    return box, lay


def _scrolling(content: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(content)
    return area


# ---------------------------------------------------------------------------------------------------------------------------------- the dialog
class FixTimeDialog(QDialog):
    """See the module's own text."""

    changed = Signal()

    def __init__(self, info, participant, parent: QWidget | None = None, *, thememgr=None, scan=None, add=None, remove=None, confirm=None,
                 debounce_ms: int | None = None, ui_memory=None):
        super().__init__(parent)
        self.ui_memory = ui_memory if ui_memory is not None else getattr(parent, "ui_memory", None)
        self.info, self.participant = info, participant
        self.pid, self.day = participant.pid, participant.day
        self._folder = participant.folder
        self.thememgr = thememgr if thememgr is not None else getattr(parent, "thememgr", None)
        self._scan, self._add, self._remove, self._confirm = scan, add, remove, confirm
        self._devices: list = []
        self._device: str | None = None
        self._generation = 0                           # counts the changes saved or taken back: a preview of an earlier state is never used
        self._runs: list = []                          # the readings (study_window.StudyScanner) that may still run
        self._preview_run = None
        self._run_key = None
        self._preview = None                           # (key, StudyInfo, ParticipantInfo) of the last preview that arrived
        self._failed = None                            # (key, sentence) of a preview that could not be made
        self._refresh_run = None
        self._stale = ""                               # why what is shown cannot be trusted after a change
        self._done_words = ""                          # "saved" or "taken back", for the words after a change
        self._news = ""
        self._progress_text = ""
        self._check_text = None
        self._syncing = False                          # one timeline is being set after the other
        self._closed = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DEBOUNCE_MS if debounce_ms is None else max(0, int(debounce_ms)))
        self._timer.timeout.connect(self._start_preview)
        self.setObjectName("FixTime")
        self.setWindowTitle(f"GazeWake - fix time - {self.pid}")
        self.setWindowIcon(icons.app_icon())
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self._build()
        self.setMinimumSize(*MIN_SIZE)
        self._style()
        if self.thememgr is not None:
            self.thememgr.changed.connect(self._theme_changed)
        self._load()
        self._fit_to_screen()
        if self.ui_memory is not None and self.ui_memory.stores:       # the size that the person gave it the last time, fitted to this screen
            keep_window(self, self.ui_memory, "dialogs/fix", place=False).restore()

    # ------------------------------------------------------------------------------------------------------------------------------ building
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(theme.SPACING[2], theme.SPACING[1], theme.SPACING[2], theme.SPACING[1])
        outer.setSpacing(theme.SPACING[1])
        self.heading = _label(f"{self.pid}, {day_text(self.day)}", "title")
        self.intro = _label(INTRO)
        head, head_lay = _column(spacing=2)
        head_lay.addWidget(self.heading)
        head_lay.addWidget(self.intro)
        outer.addWidget(head)
        body = QHBoxLayout()
        body.setSpacing(theme.SPACING[3])
        outer.addLayout(body, 1)

        self.left_area = _scrolling(self._build_choices())
        self.left_area.setFixedWidth(LEFT_W)
        body.addWidget(self.left_area)
        self.right_area = _scrolling(self._build_preview())
        self.right_area.setMinimumWidth(440)
        body.addWidget(self.right_area, 1)

        row = QHBoxLayout()
        row.setSpacing(theme.SPACING[1])
        self.message = _label()
        self.message.setObjectName("FixMessage")
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.message.setMinimumWidth(1)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self.message, 1)
        self.save_btn = _Button("Save change")
        self.save_btn.setProperty("primary", True)
        self.save_btn.clicked.connect(self.save)
        row.addWidget(self.save_btn, 0, Qt.AlignmentFlag.AlignBottom)
        self.close_btn = _Button("Close")
        self.close_btn.setToolTip("Close this window (Escape). What was not saved is dropped.")
        self.close_btn.clicked.connect(self.reject)
        row.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(row)

    def _build_choices(self) -> QWidget:
        """The left half: the device, the changes in force and the new change."""
        content, lay = _column(spacing=theme.SPACING[1])
        lay.setContentsMargins(0, 0, theme.SPACING[1], 0)

        self.device_box, devices = _column()
        devices.addWidget(_label("Which device has the wrong time?", "title"))
        self.device_group = QButtonGroup(self)
        self.device_buttons: dict = {}
        for source in CORRECTABLE:
            button = QRadioButton(_RADIO_NAMES[source])
            button.toggled.connect(functools.partial(self._device_toggled, source))
            self.device_group.addButton(button)
            self.device_buttons[source] = button
            devices.addWidget(button)
        self.nothing_label = _label("There is nothing to move for this participant: no data of the phone GPS, the wristband or the air sensor were read.")
        devices.addWidget(self.nothing_label)
        self.eye_label = _label(EYE_SENTENCE, "caption")
        devices.addWidget(self.eye_label)
        lay.addWidget(self.device_box)

        self.changes_box, changes = _column()
        changes.addWidget(_label("Changes in force", "title"))
        self.no_changes = _label("No change: the times of this device are used as the files have them.", "dim")
        changes.addWidget(self.no_changes)
        self.changes_layout = QVBoxLayout()
        self.changes_layout.setContentsMargins(0, 0, 0, 0)
        self.changes_layout.setSpacing(theme.SPACING[0])
        changes.addLayout(self.changes_layout)
        self.change_labels: list = []
        self.take_back_buttons: list = []
        lay.addWidget(self.changes_box)

        self.new_box, new = _column()
        new.addWidget(_label("New change", "title"))
        way = QHBoxLayout()
        way.addWidget(_label("Move its times", wrap=False))
        way_box = QWidget()                                    # its own parent, so that "later" and "earlier" are a pair of their own
        way_lay = QHBoxLayout(way_box)
        way_lay.setContentsMargins(theme.SPACING[1], 0, 0, 0)
        way_lay.setSpacing(theme.SPACING[3])
        self.later_btn = QRadioButton("later")
        self.later_btn.setToolTip("Choose this when the device's times are too early")
        self.later_btn.setChecked(True)
        self.earlier_btn = QRadioButton("earlier")
        self.earlier_btn.setToolTip("Choose this when the device's times are too late")
        way_lay.addWidget(self.later_btn)
        way_lay.addWidget(self.earlier_btn)
        self.later_btn.toggled.connect(self._values_changed)
        way.addWidget(way_box)
        way.addStretch(1)
        new.addLayout(way)
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.SPACING[1])
        grid.setVerticalSpacing(2)
        boxes = []
        for column, (name, top) in enumerate((("Hours", 23), ("Minutes", 59), ("Seconds", 59))):
            box = QSpinBox()
            box.setRange(0, top)
            box.setAccessibleName(name)
            box.valueChanged.connect(self._values_changed)
            words = _label(name, "caption", wrap=False)
            words.setBuddy(box)
            grid.addWidget(words, 0, column)
            grid.addWidget(box, 1, column)
            boxes.append(box)
        self.hours, self.minutes, self.seconds = boxes
        new.addLayout(grid)
        self.air_note = _label("", "caption")
        new.addWidget(self.air_note)
        self.suggest_btn = _Button("Use the suggested shift")
        self.suggest_btn.setToolTip("Only fills in the boxes. Nothing is saved.")
        self.suggest_btn.clicked.connect(self.use_suggestion)
        new.addWidget(self.suggest_btn)
        words = _label("Reason (needed)", wrap=False)
        new.addWidget(words)
        self.reason_edit = QLineEdit()
        self.reason_edit.setMaxLength(500)
        self.reason_edit.setPlaceholderText(REASON_EXAMPLE)
        self.reason_edit.setToolTip(REASON_EXAMPLE)
        self.reason_edit.setAccessibleName("Reason")
        self.reason_edit.textChanged.connect(self._reason_changed)
        words.setBuddy(self.reason_edit)
        new.addWidget(self.reason_edit)
        lay.addWidget(self.new_box)
        lay.addStretch(1)
        return content

    def _build_preview(self) -> QWidget:
        """The right half: the timeline now, the timeline with the change, and what the data check says."""
        content, lay = _column()
        self.now_label = _label("Now", "title", wrap=False)
        lay.addWidget(self.now_label)
        self.now_timeline = StudyTimeline(self.thememgr)
        self.now_timeline.setAccessibleName("Data timeline now")
        self.now_timeline.setMinimumHeight(self.now_timeline.minimumSizeHint().height())
        lay.addWidget(self.now_timeline, 2)
        self.new_label = _label("With the change (preview, not saved)", "title", wrap=False)
        lay.addWidget(self.new_label)
        self.preview_stack = QStackedWidget()
        self.waiting_page, waiting = _column()
        waiting.addStretch(1)
        self.waiting_label = _label("", "dim", wrap=False)    # never wrapped: that would make this half scroll although everything fits
        self.waiting_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.waiting_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.waiting_label.setMinimumWidth(1)
        waiting.addWidget(self.waiting_label)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(220, 10)
        self.progress.setAccessibleName("Checking the change")
        waiting.addWidget(self.progress, 0, Qt.AlignmentFlag.AlignHCenter)
        waiting.addStretch(1)
        self.preview_stack.addWidget(self.waiting_page)
        self.new_timeline = StudyTimeline(self.thememgr)
        self.new_timeline.setAccessibleName("Data timeline with the change")
        self.new_timeline.setMinimumHeight(self.new_timeline.minimumSizeHint().height())
        self.preview_stack.addWidget(self.new_timeline)
        lay.addWidget(self.preview_stack, 2)
        self.check_view = QTextBrowser()
        self.check_view.setOpenLinks(False)
        self.check_view.setAccessibleName("What the data check says")
        self.check_view.setTabChangesFocus(True)
        self.check_view.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.check_view.setMinimumHeight(72)
        lay.addWidget(self.check_view, 3)
        self.now_timeline.viewChanged.connect(functools.partial(self._follow, self.new_timeline))
        self.new_timeline.viewChanged.connect(functools.partial(self._follow, self.now_timeline))
        return content

    def _style(self) -> None:
        t = theme.current()
        self.setStyleSheet(
            f"QTextBrowser {{ background: {t.panel}; border: 1px solid {t.border}; border-radius: 6px; }}"
            f"QTextBrowser:focus {{ border: 1px solid {t.accent_text}; }}"
            f"QFrame#FixChange {{ background: {t.panel}; border: 1px solid {t.border_strong}; border-radius: 6px; }}"
            f"QPushButton[primary=\"true\"]:disabled {{ background: {t.raised}; border-color: {t.border}; color: {t.text_faint}; }}"
            f"QPushButton:focus {{ border: 2px solid {t.text}; }}"
            f"QRadioButton:disabled {{ color: {t.text_faint}; }}"
            f"QRadioButton::indicator {{ width: 12px; height: 12px; border: 1px solid {t.text_dim}; border-radius: 7px; background: {t.panel}; }}"
            f"QRadioButton::indicator:checked {{ border: 1px solid {t.accent_text}; background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, "
            f"fy:0.5, stop:0 {t.accent_text}, stop:0.55 {t.accent_text}, stop:0.68 {t.panel}, stop:1 {t.panel}); }}"
            f"QRadioButton::indicator:focus {{ border: 2px solid {t.text}; }}"
            f"QRadioButton::indicator:disabled {{ border-color: {t.border_strong}; }}"
            f"QLineEdit {{ background: {t.panel}; border: 1px solid {t.border_strong}; border-radius: 4px; padding: 3px 4px; }}"
            f"QLineEdit:focus {{ border: 1px solid {t.accent_text}; }}"
            f"QLineEdit:disabled {{ color: {t.text_faint}; border-color: {t.border}; }}")

    def _theme_changed(self, _name: str) -> None:
        self._style()
        self._check_text = None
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

    def _set_tab_order(self) -> None:
        order = [*self.device_buttons.values(), *self.take_back_buttons, self.later_btn, self.earlier_btn, self.hours, self.minutes, self.seconds,
                 self.suggest_btn, self.reason_edit, self.save_btn, self.close_btn, self.now_timeline, self.new_timeline, self.check_view]
        for a, b in zip(order, order[1:]):
            QWidget.setTabOrder(a, b)

    # ------------------------------------------------------------------------------------------------------------------------------ the state of the study
    def _find(self, info):
        """This dialog's participant in another reading of the study, None when it is not there."""
        same = [p for p in info.participants if p.pid == self.pid and p.day == self.day]
        return next((p for p in same if p.folder == self._folder), same[0] if len(same) == 1 else None)

    def _load(self) -> None:
        """Show self.info and self.participant: the devices that can be chosen (the chosen one stays), and everything about it."""
        info, p = self.info, self.participant
        self._devices = devices_of(info, p)
        chosen = self._device if self._device in self._devices else preferred_device(info, p, self._devices)
        if self._device is not None and chosen != self._device:
            self._set_boxes(0)                                 # a shift meant for one device never moves over to another
        self._device = chosen
        names = day_people(info, self.day)
        shared = f"({'shared' if len(names) > 1 else 'used'} by {_listed(names)})"
        self.device_buttons["air"].setText(f"Air sensor file of {day_text(self.day)}\n{shared}")
        self.device_group.setExclusive(False)                  # so that all can be unchecked when nothing can be chosen
        for source, button in self.device_buttons.items():
            button.blockSignals(True)
            button.setVisible(source in self._devices)
            button.setChecked(source == chosen)
            button.blockSignals(False)
        self.device_group.setExclusive(True)
        self.nothing_label.setVisible(not self._devices)
        self._show_device()

    def _show_device(self) -> None:
        """What belongs to the chosen device: its changes in force, the suggestion, the note about a shared file and the timeline."""
        self._fill_changes()
        shift = suggested_shift(self.info, self.participant, self._device) if self._device else None
        self.suggest_btn.setVisible(shift is not None)
        if shift is not None:
            self.suggest_btn.setText(f"Use the suggested shift ({shift_text(shift)})")
        names = day_people(self.info, self.day)
        self.air_note.setText(f"This moves the air sensor times for everyone on this day: {', '.join(names)}." if self._device == "air" else "")
        self.air_note.setVisible(self._device == "air")
        self._show_now()
        self._set_tab_order()
        self._render()

    def _fill_changes(self) -> None:
        while self.changes_layout.count():
            widget = self.changes_layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()                           # later: the button that was just pressed may be among them
        self.change_labels, self.take_back_buttons = [], []
        found = changes_of(self.info, self.participant, self._device) if self._device else []
        for c in found:
            frame = QFrame()
            frame.setObjectName("FixChange")
            row = QHBoxLayout(frame)
            row.setContentsMargins(theme.SPACING[1], theme.SPACING[0], theme.SPACING[0], theme.SPACING[0])
            words = _label(f"Moved {study_corrections.shift_text(c.shift_s)} (saved {self._date_of(c)}).\nReason: {c.reason}")
            words.setMinimumWidth(1)                           # a very long word never widens the column
            row.addWidget(words, 1)
            button = _Button("Take back")
            button.setToolTip("Remove this change. You are asked first. The files are not changed.")
            button.setAccessibleName(f"Take back: moved {study_corrections.shift_text(c.shift_s)}")
            button.clicked.connect(functools.partial(self._take_back_clicked, c))
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
            self.changes_layout.addWidget(frame)
            self.change_labels.append(words)
            self.take_back_buttons.append(button)
        self.no_changes.setVisible(not found)

    def _date_of(self, correction) -> str:
        """The day on which a change was saved, on the clock of the study."""
        t = calendar.timegm(time.strptime(correction.made_utc, "%Y-%m-%dT%H:%M:%SZ"))
        return LocalClock(self.info.settings.local_tz).full_day(t)

    # ------------------------------------------------------------------------------------------------------------------------------ the values
    def device(self) -> str | None:
        """The chosen device: "gps", "wrist", "air" or None."""
        return self._device

    def shift_s(self) -> int:
        """The shift in the boxes, in seconds (+ later)."""
        size = self.hours.value() * 3600 + self.minutes.value() * 60 + self.seconds.value()
        return -size if self.earlier_btn.isChecked() else size

    def _set_boxes(self, shift: int) -> None:
        """Fill the boxes without starting anything."""
        widgets = (self.later_btn, self.earlier_btn, self.hours, self.minutes, self.seconds)
        for w in widgets:
            w.blockSignals(True)
        size = min(abs(int(shift)), 23 * 3600 + 59 * 60 + 59)
        (self.earlier_btn if shift < 0 else self.later_btn).setChecked(True)
        self.hours.setValue(size // 3600)
        self.minutes.setValue(size % 3600 // 60)
        self.seconds.setValue(size % 60)
        for w in widgets:
            w.blockSignals(False)

    def use_suggestion(self) -> None:
        """Fill the boxes with the shift that the data check suggests. Nothing is saved."""
        shift = suggested_shift(self.info, self.participant, self._device) if self._device else None
        if shift is not None and not self._locked():
            self._set_boxes(shift)
            self._values_changed()

    def _device_toggled(self, source: str, on: bool) -> None:
        if on and source != self._device:
            self._device = source
            self._news = ""
            self._set_boxes(0)                                 # a shift meant for one device never moves over to another
            self._drop_preview()
            self._show_device()

    def _values_changed(self, *_args) -> None:
        """A box or "later" / "earlier" changed: a preview of other values no longer counts, and a new one is made shortly after the last change."""
        self._news = ""
        self._failed = None
        self._timer.stop()
        key = self._key()
        if self._preview_run is not None and self._run_key != key:
            self._cancel_preview_run()
        if key is not None and self._preview_run is None and not self._has_preview() and not self._locked() and not self._closed:
            self._timer.start()
        elif self._has_preview():
            self._show_preview()
        self._render()

    def _reason_changed(self, _text: str) -> None:
        self._news = ""
        self._render()

    def _key(self):
        """What a preview belongs to: the device, the participant, the shift and the state of the saved changes. None when there is nothing to look at."""
        shift = self.shift_s()
        if self._device is None or shift == 0:
            return None
        return self._device, self.pid, self.day, shift, self._generation

    def _has_preview(self) -> bool:
        key = self._key()
        return key is not None and self._preview is not None and self._preview[0] == key

    def _locked(self) -> bool:
        return self._refresh_run is not None or bool(self._stale)

    @property
    def busy(self) -> bool:
        """True while a change is about to be checked, is being checked, or the study is being read again."""
        return self._timer.isActive() or self._preview_run is not None or self._refresh_run is not None

    def can_save(self) -> bool:
        """The shift is not zero, a reason is given, and the preview of exactly these values has arrived."""
        return not self._closed and not self._locked() and self._has_preview() and bool(self.reason_edit.text().strip())

    # ------------------------------------------------------------------------------------------------------------------------------ the readings
    def _new_run(self, preview: tuple):
        from .study_window import StudyScanner                 # here, so that the study window can import this module
        scan = self._scan if self._scan is not None else _default_scan
        run = StudyScanner(self.info.root, scan=functools.partial(scan, preview=preview), parent=self)
        self._runs = [r for r in self._runs if r.is_running] + [run]
        self.progress.setValue(0)
        self._progress_text = ""
        return run

    def _cancel_preview_run(self) -> None:
        if self._preview_run is not None:
            self._preview_run.cancel()
            self._preview_run = self._run_key = None

    def _drop_preview(self) -> None:
        self._timer.stop()
        self._cancel_preview_run()
        self._preview = self._failed = None

    def _start_preview(self) -> None:
        key = self._key()
        if key is None or self._closed or self._locked() or self._has_preview():
            return
        self._cancel_preview_run()
        source, shift = self._device, self.shift_s()
        record = Correction(PREVIEW_ID, source, self.day, None if source == "air" else self.pid, shift, PREVIEW_REASON, _now_utc())
        run = self._new_run((record,))
        self._preview_run, self._run_key = run, key
        run.progress.connect(functools.partial(self._run_progress, run))
        run.finished.connect(functools.partial(self._preview_done, run, key))
        run.failed.connect(functools.partial(self._preview_failed, run, key))
        run.start()
        self._render()

    def _run_progress(self, run, fraction: float, text: str) -> None:
        if run is self._preview_run or run is self._refresh_run:
            self.progress.setValue(int(round(max(0.0, min(1.0, fraction)) * 1000)))
            self._progress_text = text
            self._render()

    def _preview_done(self, run, key, info) -> None:
        if run is not self._preview_run or key != self._key():
            return                                             # a reading that was given up
        self._preview_run = self._run_key = None
        person = self._find(info)
        if person is None:
            self._failed = (key, GONE)
        else:
            self._preview = (key, info, person)
            self._show_preview()
        self._render()
        if self._has_preview() and not self.reason_edit.text().strip():
            low = self.reason_edit.mapTo(self.left_area.widget(), QPoint(0, self.reason_edit.height())).y()
            self.left_area.ensureVisible(0, low, 0, theme.SPACING[0])      # in a low window the box can lie below the edge

    def _preview_failed(self, run, key, message: str) -> None:
        if run is not self._preview_run or key != self._key():
            return
        self._preview_run = self._run_key = None
        self._failed = (key, message)
        self._render()

    def _start_refresh(self) -> None:
        run = self._new_run(())
        self._refresh_run = run
        run.progress.connect(functools.partial(self._run_progress, run))
        run.finished.connect(functools.partial(self._refresh_done, run))
        run.failed.connect(functools.partial(self._refresh_failed, run))
        run.start()
        self._render()

    def _refresh_done(self, run, info) -> None:
        if run is not self._refresh_run:
            return
        self._refresh_run = None
        person = self._find(info)
        if person is None:
            self._refresh_stopped(GONE)
            return
        self.info, self.participant = info, person
        self._load()
        if self._key() is not None:
            self._timer.start()
        self._render()

    def _refresh_failed(self, run, message: str) -> None:
        if run is self._refresh_run:
            self._refresh_run = None
            self._refresh_stopped(message)

    def _refresh_stopped(self, why: str) -> None:
        self._stale = (f"Your change was {self._done_words}, but the study folder could not be read again. {why} Close this window and open the study folder "
                       "again.")
        self._render()

    # ------------------------------------------------------------------------------------------------------------------------------ saving and taking back
    def save(self) -> bool:
        """The button "Save change". False when nothing was saved."""
        if not self.can_save():
            return False
        source, shift = self._device, self.shift_s()
        add = self._add if self._add is not None else study_corrections.add
        try:
            add(self.info.root, source, self.day, None if source == "air" else self.pid, shift, self.reason_edit.text().strip())
        except StudyError as e:
            self._tell(f"[!] {e}")
            return False
        except Exception as e:                                 # noqa: BLE001 - what the store did not foresee is said, never lost
            self._tell(f"[!] The change could not be saved because of an unexpected error ({type(e).__name__}).")
            return False
        self._set_boxes(0)                                     # the same shift is not saved a second time by mistake
        self.reason_edit.blockSignals(True)
        self.reason_edit.clear()
        self.reason_edit.blockSignals(False)
        self._after_change("saved", f"Saved: {_device_words(source, self.day)} are moved {study_corrections.shift_text(shift)}. The files were not changed.")
        return True

    def _take_back_clicked(self, correction, _checked: bool = False) -> None:
        self.take_back(correction)

    def take_back(self, correction) -> bool:
        """The button "Take back" of a change in force: asks first. False when nothing was taken back."""
        if self._closed or self._locked():
            return False
        moved = study_corrections.shift_text(correction.shift_s)
        details = f"{SOURCE_NAMES[correction.source]}, {day_text(correction.day)}: moved {moved}.\nReason: {correction.reason}\n"
        if correction.source == "air":
            details += f"This changes the air sensor times for everyone on this day: {', '.join(day_people(self.info, self.day))}.\n"
        details += "The files are not changed."
        confirm = self._confirm if self._confirm is not None else _ask_take_back
        if not confirm(self, "Take back this change?", details) or self._closed or self._locked():
            return False
        remove = self._remove if self._remove is not None else study_corrections.remove
        try:
            remove(self.info.root, correction.id)
        except StudyError as e:
            self._tell(f"[!] {e}")
            return False
        except Exception as e:                                 # noqa: BLE001
            self._tell(f"[!] The change could not be taken back because of an unexpected error ({type(e).__name__}).")
            return False
        self._after_change("taken back", f"Taken back: {_device_words(correction.source, correction.day)} are no longer moved {moved}. The files were not "
                           "changed.")
        return True

    def _after_change(self, done_words: str, news: str) -> None:
        """The saved changes are other ones now: every preview is dropped, the others are told, and the study is read again."""
        self._generation += 1
        self._drop_preview()
        self._done_words = done_words
        self._news = news
        self.close_btn.setFocus()
        self._start_refresh()                                  # first, so that nothing here can be pressed while others react
        self.changed.emit()

    def _tell(self, text: str) -> None:
        self._news = text
        self._render()

    # ------------------------------------------------------------------------------------------------------------------------------ the screen
    def _show_now(self) -> None:
        self._syncing = True
        self.now_timeline.set_participant(drawn(self.participant), self.info.settings)
        self._syncing = False
        self._frame([self.now_timeline], [self.participant], self.info.settings)

    def _show_preview(self) -> None:
        _key, info, person = self._preview
        self._syncing = True
        self.new_timeline.set_participant(drawn(person), info.settings)
        self._syncing = False
        self._frame([self.now_timeline, self.new_timeline], [self.participant, person], info.settings)

    def _frame(self, timelines: list, people: list, settings) -> None:
        """Give the timelines one and the same stretch of time, so that a moved bar is seen to move."""
        view = common_view(people, self._device, max(0, settings.pad_min) * 60) or timelines[0].view()
        low, high = min([t.lo for t in timelines] + [view[0]]), max([t.hi for t in timelines] + [view[1]])
        self._syncing = True
        for t in timelines:
            t.lo, t.hi = low, high
            t.set_view(*view)
            t.update()
        self._syncing = False

    def _follow(self, other, start: float, end: float) -> None:
        """Zooming or moving one timeline does the same to the other."""
        if not self._syncing and self._has_preview():
            self._syncing = True
            other.set_view(start, end)
            self._syncing = False

    def _render(self) -> None:
        """Bring what can be pressed, the preview, the text of the data check and the line at the bottom in step with the state."""
        locked, key, have = self._locked(), self._key(), self._has_preview()
        failed = self._failed[1] if self._failed is not None and key is not None and self._failed[0] == key else ""
        reading = self._refresh_run is not None
        self.device_box.setEnabled(not locked)
        self.changes_box.setEnabled(not locked)
        self.new_box.setEnabled(not locked and self._device is not None)
        self.save_btn.setEnabled(self.can_save())

        pending = False
        if self._stale:
            waiting = "No preview."
        elif reading:
            waiting, pending = "Reading the study folder again...", True
        elif self._device is None:
            waiting = "There is nothing to move for this participant."
        elif key is None:
            waiting = "Set on the left how far to move the times.\nThe change is then shown here."
        elif failed:
            waiting = "The change could not be checked."
        else:
            waiting, pending = "Checking the change...", True
        if pending and self._progress_text and (reading or self._preview_run is not None):
            waiting += f"\n{self._progress_text}"
        self.waiting_label.setText(waiting)
        self.progress.setVisible(pending)
        self.preview_stack.setCurrentWidget(self.new_timeline if have and not locked else self.waiting_page)
        self._show_check(key, have and not locked, failed)

        if self._stale:
            line = f"[!] {self._stale}"
        elif self._news:
            line = f"{self._news} Reading the study folder again..." if reading else self._news
        elif reading:
            line = "Reading the study folder again..."
        elif self._device is None:
            line = "There is nothing to move for this participant."
        elif key is None:
            line = "To save a change, first set how far to move the times."
        elif failed:
            line = "The change cannot be saved, because it could not be checked."
        elif not have:
            line = "Please wait: the change is being checked. Nothing is saved yet."
        elif not self.reason_edit.text().strip():
            line = "To save, write a short reason."
        else:
            line = "Nothing is saved until you press \"Save change\"."
        self.message.setText(line)

    def _show_check(self, key, have: bool, failed: str) -> None:
        tokens = theme.current()
        shared = self._device == "air"

        def of(info, person) -> list:
            return [p for p in info.participants if p.day == self.day] if shared else [person]

        if self._stale or self._refresh_run is not None:
            text = ""
        elif have:
            _key, info, person = self._preview
            text = check_html(of(info, person), tokens, "What the data check says with the change", shared)
        elif failed:
            text = f"<p>{html.escape('The change could not be checked. ' + failed)}</p>"
        elif key is not None:
            text = "<p>The data check has not looked at this change yet.</p>"
        else:
            text = check_html(of(self.info, self.participant), tokens, "What the data check says now", shared)
        if text != self._check_text:                           # not set again: the person may have scrolled
            self._check_text = text
            self.check_view.setHtml(text)

    # ------------------------------------------------------------------------------------------------------------------------------ keys and closing
    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ShortcutOverride:
            ev.accept()                                        # the key goes to the widget that has the focus, never to a shortcut of an open viewer
            return True
        return super().event(ev)

    def keyPressEvent(self, ev) -> None:
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            ev.accept()                                        # Enter in a box saves nothing and closes nothing
            return
        super().keyPressEvent(ev)

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        if self._device is not None and not ev.spontaneous():
            self.device_buttons[self._device].setFocus()

    def shutdown(self, timeout: float = CLOSE_WAIT_S) -> bool:
        """Stop every reading and wait for its worker; after this the dialog reports nothing more. True when all workers have ended (one that is in the
        middle of a very large file for longer than `timeout` seconds is left to end by itself)."""
        self._closed = True
        self._timer.stop()
        for run in self._runs:
            run.cancel()
        self._preview_run = self._run_key = self._refresh_run = None
        deadline = time.monotonic() + timeout
        ended = [run.wait(max(0.0, deadline - time.monotonic())) for run in self._runs]
        return all(ended)

    def done(self, code: int) -> None:
        self.shutdown()                                        # every way of closing a dialog comes here
        super().done(code)

    def closeEvent(self, ev) -> None:
        self.shutdown()                                        # ... but closing one that was never shown does not
        super().closeEvent(ev)
