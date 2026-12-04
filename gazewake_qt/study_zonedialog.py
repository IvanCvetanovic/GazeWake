""""Time zones": the dialog in which a person chooses the two time zones of a study: the clock of the people (the day folders and the times shown on screen) and the
zone of the air sensor's time stamps. The choice is kept in <study folder>/_gazewake/settings.json (study_settings.py); the data files are never changed.

    dialog = ZoneDialog(study_folder, data_folder, parent)     # the folder that the person chose, and the folder that holds its day folders (the same for a new study)
    dialog.changed.connect(read_the_study_again)               # emitted once, after the zones were saved
    dialog.open()                                              # a dialog is used once: make a new one each time

It shows, for each zone, what the study has now and where that comes from (this study's own settings file, the older database program's file, or the program's
default), and says in plain words what saving does, among it whether the study has saved time changes. A zone is chosen from a list or typed; the list can be searched
by typing (any part of a name), and a name that is not in it is accepted when the PC knows it. Without a list of its own the PC is offered a built-in list of common
zones. "Save" writes nothing and makes no file when the choice is what the study has already, and "Cancel" never does.

The size of the dialog is there the next time (`ui_memory`, taken from the parent). What is typed or chosen in it and not saved is not kept: it starts afresh.

Keyboard: Tab and Shift+Tab move (the two boxes, the text, Save, Cancel); in a box the arrow keys and typing choose, Alt+Down opens the list; on the text the arrow keys and
Page Up / Page Down scroll it; Space or Enter presses the button that has the focus; Escape closes. Enter in a box never saves anything. Keys pressed here never reach
the viewer. The mouse wheel scrolls the text and never changes a zone, also when the pointer is over a box.

For tests: the keyword arguments `now(folder, data_folder) -> study_settings.ZoneState`, `save(folder, data_folder, local_tz, air_tz)` and `names() -> list` replace
study_settings.now_in_force, .save_zones and .zone_names.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QComboBox, QCompleter, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from . import icons, screens, study_settings, theme
from .study_model import StudyError
from .study_settings import OLDER_WORDS, SAVING_WORDS, changes_words
from .ui_memory import keep_window

__all__ = ["ZoneDialog", "MEMORY_NAME", "INTRO", "LOCAL_WORDS", "AIR_WORDS", "OFFSET_WORDS", "SAVING_WORDS", "OLDER_WORDS", "changes_words"]

MEMORY_NAME = "dialogs/zones"                          # what the person sets of this dialog that is kept: its size
DEFAULT_SIZE = (700, 760)                              # high enough for all the text, also with the paragraph about the older file; cut to the screen (the text scrolls)
MIN_SIZE = (520, 300)                                  # the text scrolls when the dialog is lower than it needs; it fits a 1366 x 768 screen at 150 % (895 x 432 of room)
INTRO = ("A time zone says which clock a set of times is written on. A study needs two. Choose them and press \"Save\": the study folder is then read again with "
         "the new zones. The data files are never changed; the choice is kept in the study's own notes, in the file settings.json in the folder _gazewake.")
LOCAL_WORDS = ("Clock of the people", "The zone of the day folders and of the times that are shown on screen and in the table: the clock on which the walks "
               "were made. Choose the zone of the place where the study was run.")
AIR_WORDS = ("Clock of the air sensor", "The zone of the time stamps in the air-sensor files. These files give the local time without a zone, and the heading of "
             "a file (for example UTC+01:00) has to fit this zone on the days in the file: a file that does not fit is not used, and the data check says so.")
OFFSET_WORDS = "For a study that was run in one place, both are the same zone."


def _label(text: str = "", role: str | None = None, wrap: bool = True) -> QLabel:
    """A label that shows its text as it is (a problem sentence may hold anything)."""
    out = QLabel(text)
    out.setTextFormat(Qt.TextFormat.PlainText)
    out.setWordWrap(wrap)
    if role:
        out.setProperty("role", role)
    return out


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


class _ZoneBox(QComboBox):
    """An editable list of zone names that can be searched by typing any part of a name. Enter in it only closes the list: it never presses a button. The mouse
    wheel scrolls the dialog and never changes the zone (as in the boxes of "Add data")."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)      # a turn of the wheel over the box does not give it the focus

    def wheelEvent(self, ev) -> None:
        ev.ignore()

    def keyPressEvent(self, ev) -> None:
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            ev.accept()
            return
        super().keyPressEvent(ev)


class ZoneDialog(QDialog):
    """See the module's own text."""

    changed = Signal()

    def __init__(self, folder, data_folder, parent: QWidget | None = None, *, thememgr=None, ui_memory=None, now=None, save=None, names=None):
        super().__init__(parent)
        self.ui_memory = ui_memory if ui_memory is not None else getattr(parent, "ui_memory", None)
        self.thememgr = thememgr if thememgr is not None else getattr(parent, "thememgr", None)
        self.folder, self.data_folder = os.fsdecode(os.fspath(folder)), os.fsdecode(os.fspath(data_folder))
        self._now = now if now is not None else study_settings.now_in_force
        self._save = save if save is not None else study_settings.save_zones
        self._names = names if names is not None else study_settings.zone_names
        self._offered: list = []                               # the names of the list (asked once: the PC's own list can be long)
        self.state: study_settings.ZoneState | None = None     # what the study has now (None: it could not be read)
        self.saved = False                                     # the zones were saved by this dialog
        self.settings = None                                   # the study_model.StudySettings that were saved
        self.setObjectName("StudyZones")
        self.setWindowTitle("GazeWake - time zones")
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
            keep_window(self, self.ui_memory, MEMORY_NAME, place=False).restore()

    # ------------------------------------------------------------------------------------------------------------------------------ building
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(theme.SPACING[2], theme.SPACING[1], theme.SPACING[2], theme.SPACING[1])
        outer.setSpacing(theme.SPACING[1])
        self.heading = _label("Time zones of this study", "title")
        outer.addWidget(self.heading)

        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, theme.SPACING[1], 0)
        lay.setSpacing(theme.SPACING[1])
        self.intro = _label(INTRO)
        lay.addWidget(self.intro)
        self.local_box, self.local_now, self.local_note = self._zone_part(lay, LOCAL_WORDS, "Time zone of the clock of the people")
        self.air_box, self.air_now, self.air_note = self._zone_part(lay, AIR_WORDS, "Time zone of the air sensor")
        lay.addWidget(_label(OFFSET_WORDS, "caption"))
        self.changes_label = _label("", "title")
        lay.addWidget(self.changes_label)
        self.saving_title = _label("What saving does", "title")
        lay.addWidget(self.saving_title)
        self.saving_labels = [_label(f"{number}. {text}") for number, text in enumerate(SAVING_WORDS, 1)]
        for label in self.saving_labels:
            lay.addWidget(label)
        self.older_label = _label(f"{len(SAVING_WORDS) + 1}. {OLDER_WORDS}")         # only for a study that has the older program's file and none of its own
        self.older_label.setVisible(False)
        lay.addWidget(self.older_label)
        lay.addStretch(1)
        self.area = QScrollArea()
        self.area.setObjectName("ZoneText")
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        self.area.setFocusPolicy(Qt.FocusPolicy.StrongFocus)                           # so that the arrow keys and Page Down can scroll to the end of the text
        self.area.setAccessibleName("The time zones and what saving does: arrow keys and Page Down scroll")
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.area.setWidget(content)
        outer.addWidget(self.area, 1)

        row = QHBoxLayout()
        row.setSpacing(theme.SPACING[1])
        self.message = _label()
        self.message.setObjectName("ZoneMessage")
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.message.setMinimumWidth(1)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self.message, 1)
        self.save_btn = _Button("Save")
        self.save_btn.setProperty("primary", True)
        self.save_btn.setToolTip("Save the two time zones and read the study folder again")
        self.save_btn.clicked.connect(self.save)
        row.addWidget(self.save_btn, 0, Qt.AlignmentFlag.AlignBottom)
        self.cancel_btn = _Button("Cancel")
        self.cancel_btn.setToolTip("Close this window and change nothing (Escape)")
        self.cancel_btn.clicked.connect(self.reject)
        row.addWidget(self.cancel_btn, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(row)
        for a, b in zip((self.local_box, self.air_box, self.area, self.save_btn, self.cancel_btn), (self.air_box, self.area, self.save_btn, self.cancel_btn, self.local_box)):
            QWidget.setTabOrder(a, b)

    def _zone_part(self, lay: QVBoxLayout, words: tuple, accessible: str) -> tuple:
        """The heading, the explanation, what the study has now, the box and the note about what was typed, of one of the two zones."""
        title, caption = words
        part = QWidget()
        inner = QVBoxLayout(part)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(2)
        heading = _label(title, "title")
        inner.addWidget(heading)
        inner.addWidget(_label(caption, "caption"))
        now = _label("", "dim")
        now.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        inner.addWidget(now)
        box = _ZoneBox()
        box.setEditable(True)
        box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        box.setMaxVisibleItems(12)
        box.setAccessibleName(accessible)
        box.setToolTip("Choose a zone from the list, or type any part of its name to search the list, or type a name that is not in it")
        completer = box.completer()
        if completer is not None:
            completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        heading.setBuddy(box)
        inner.addWidget(box)
        note = _label("", "caption")
        inner.addWidget(note)
        lay.addWidget(part)
        box.currentTextChanged.connect(self._edited)
        return box, now, note

    def _style(self) -> None:
        t = theme.current()
        self.setStyleSheet(
            f"QPushButton[primary=\"true\"]:disabled {{ background: {t.raised}; border-color: {t.border}; color: {t.text_faint}; }}"
            f"QPushButton:focus {{ border: 2px solid {t.text}; }}"
            f"QScrollArea#ZoneText {{ border: 2px solid transparent; }}"             # the frame is there all the time, so that the text does not move when it has the focus
            f"QScrollArea#ZoneText:focus {{ border: 2px solid {t.text}; }}"
            f"QComboBox QAbstractItemView {{ background: {t.panel}; color: {t.text}; selection-background-color: {t.selection}; selection-color: {t.text}; }}")

    def _theme_changed(self, _name: str) -> None:
        self._style()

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

    # ------------------------------------------------------------------------------------------------------------------------------ what the study has now
    def _load(self) -> None:
        """Read what the study has and show it; the boxes start with the zones in force. When the settings cannot be used, the sentence is shown and nothing can
        be saved."""
        try:
            self.state = self._now(self.folder, self.data_folder)
        except StudyError as e:
            self.state = None
            self.changes_label.setText("")
            self.local_now.setText("")
            self.air_now.setText("")
            self.older_label.setVisible(False)
            for box in (self.local_box, self.air_box):
                box.setEnabled(False)
            self.save_btn.setEnabled(False)
            self.say(f"[!] The time zones cannot be changed now. {e}")
            return
        names = self._offered = list(self._names())
        for box, zone, origin, now in ((self.local_box, self.state.local_tz, self.state.local_from, self.local_now),
                                       (self.air_box, self.state.air_tz, self.state.air_from, self.air_now)):
            box.blockSignals(True)
            box.clear()
            box.addItems(names if zone in names else [zone] + names)             # the zone in force is always in the list
            box.setCurrentText(zone)
            box.blockSignals(False)
            now.setText(f"Now: {zone}, from {study_settings.where_from(origin)}.")
        self.changes_label.setText(changes_words(self.state.changes, self.state.changes_problem))
        self.older_label.setVisible(getattr(self.state, "source", "") == "older")      # the first save moves every setting into the study's own file
        self._edited()

    @property
    def wanted(self) -> tuple:
        """(clock of the people, zone of the air sensor) as typed or chosen now, trimmed; not yet checked."""
        return self.local_box.currentText().strip(), self.air_box.currentText().strip()

    def _check(self, box: QComboBox, note: QLabel) -> str | None:
        """The zone in the box as it would be saved, None (and the sentence in `note`) when it cannot be."""
        try:
            zone = study_settings.check_zone(box.currentText(), self._offered)
        except StudyError as e:
            note.setText(f"[!] {e}{self._hint(box.currentText())}")
            return None
        note.setText("")
        return zone

    def _hint(self, typed: str) -> str:
        """A part of a name (a city alone, for example) is not a zone. When exactly one name of the list holds what was typed it is named, never taken in its place."""
        text = typed.strip().casefold()
        fits = [name for name in self._offered if text and text in name.casefold()]
        return f" Did you mean {fits[0]}? Choose it from the list that opens while you type." if len(fits) == 1 else ""

    def _edited(self, *_args) -> None:
        self._check(self.local_box, self.local_note)
        self._check(self.air_box, self.air_note)
        if self.message.text() and not self.saved:
            self.say("")                                                      # a sentence about an earlier Save no longer fits what is typed now

    def say(self, text: str) -> None:
        self.message.setText(text)
        self.message.setToolTip(text)

    # ------------------------------------------------------------------------------------------------------------------------------ saving
    def save(self, _checked: bool = False) -> bool:
        """The button "Save": check both names; a choice that is the one in force closes the dialog without writing anything; else save and close. False when
        nothing was saved (the dialog then says why, or is closed)."""
        if self.state is None or self.saved:
            return False
        local = self._check(self.local_box, self.local_note)
        air = self._check(self.air_box, self.air_note)
        if local is None or air is None:
            self.say("[!] Nothing was saved: a time zone is not right. " + (self.local_note if local is None else self.air_note).text().removeprefix("[!] "))
            (self.local_box if local is None else self.air_box).setFocus()
            return False
        if (local, air) == (self.state.local_tz, self.state.air_tz):
            self.reject()                                                     # nothing to save: no file is touched
            return False
        try:
            self.settings = self._save(self.folder, self.data_folder, local, air)
        except StudyError as e:
            self.say(f"[!] Nothing was saved. {e}")
            return False
        self.saved = True
        self.changed.emit()
        self.accept()
        return True

    # ------------------------------------------------------------------------------------------------------------------------------ keys
    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ShortcutOverride:
            ev.accept()                                                       # a key typed here never reaches a shortcut of an open viewer
            return True
        return super().event(ev)

    def keyPressEvent(self, ev) -> None:
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):                 # Enter in a box saves nothing
            ev.accept()
            return
        super().keyPressEvent(ev)

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        if not ev.spontaneous():
            (self.local_box if self.local_box.isEnabled() else self.cancel_btn).setFocus()
