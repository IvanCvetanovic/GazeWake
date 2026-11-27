"""The Marks panel and the actions of the hand marks (the model is marks.py, the lane on the timeline is in timeline.py).

`MarksActions` makes the QActions once (menu entries, buttons and keys all trigger the same ones):

    A                 a mark at the playhead (a point)                Shift + A     a stretch of 3 seconds
    1 ... 9           the label of that key goes to the selected mark (with none selected: a point with that label is made at the playhead)
    Delete            delete the selected mark                         Ctrl + Z, Ctrl + Y (or Ctrl + Shift + Z)    undo, redo
    Export CSV...     the marks as the CSV file of the browser viewer's "Save notes" (a save dialog; `save_dialog` can be replaced)
    Labels...         the labels of the keys 1 to 9

The keys are application wide shortcuts (they also work in a floating panel). A text field keeps its own keys: Qt does not hand a letter, a digit, Delete or
Ctrl + Z to a shortcut while a line edit or a text box has the focus (it asks the focused widget first), so typing "a" or "1" into a label never makes a mark.

`MarksPanel`: the save state ("Saved", "Saving...", "Not saved: <reason>"), where the notes are kept, the list of marks (a click jumps the playhead to the mark), the
buttons, and the form of the selected mark (label with the nine presets, lane, start and end with "Set to playhead", note). Every change of a field is one undo step.
"""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QCoreApplication, QModelIndex, QObject, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence, QTextCursor
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSplitter, QTableView, QVBoxLayout, QWidget)

from . import theme
from .marks import DEFAULT_LANE, DEFAULT_SPAN_MS, NO_LABEL, is_generated, parse_time
from .panels import PanelBody
from .scale import format_time
from .ui_memory import UiMemory, keep_columns, keep_splitter, keep_window

__all__ = ["MarksActions", "MarksPanel", "MarksTableModel", "LabelsDialog", "NoteEdit", "time_text", "zone_sentence", "READ_ONLY_TEXT", "CSV_NAME"]

CSV_NAME = "gazewake_annotations.csv"                      # the name the browser viewer gives the same file
READ_ONLY_TEXT = "This mark was made by the stimulus part of the browser viewer. It is shown here but cannot be changed in this window."
NOTE_LIMIT = 2000


def zone_sentence(store) -> str:
    """What the export message says about the clock-time columns: the zone they are in, or, when the zone asked for could not be used, the one sentence that says so."""
    if getattr(store, "zone_note", ""):
        return store.zone_note
    return "The clock times in it are UTC." if store.tz == "UTC" else f"The clock times in it are local time in {store.tz}."


def time_text(it: dict) -> str:
    """'m:ss.mmm' for a point, 'm:ss.mmm - m:ss.mmm' for a stretch."""
    return format_time(it["t0_ms"]) if it["t1_ms"] is None else f"{format_time(it['t0_ms'])} - {format_time(it['t1_ms'])}"


# ---------------------------------------------------------------------------------------------------------------------------------- the actions
class MarksActions(QObject):
    """The actions of the marks, bound to a MarkStore and the controller (for the playhead). Add them to a window with `install(window)`."""

    def __init__(self, store, ctl, window: QWidget):
        super().__init__(window)
        self.store, self.ctl, self.window = store, ctl, window
        self.save_dialog = self._ask_for_path                  # (parent, suggested file name) -> path or ""; a test replaces it
        self.labels_dialog = None                              # set by the panel
        self.memory = UiMemory()                               # where the size of the labels dialog and the folder of the export are kept (the window gives its own)
        self.close_prompt = self._ask_close                    # (parent, sentence) -> True to close anyway; a test replaces it
        self.add_point = self._action("Add a mark at the playhead", self._on_add_point, "A", "Mark this moment (a point) at the playhead")
        self.add_span = self._action("Add a 3-second stretch at the playhead", self._on_add_span, "Shift+A", "Mark a stretch of 3 seconds from the playhead on")
        self.labels = [self._action(f"Label {n}", lambda n=n: self.store.apply_preset(n, self.ctl.playhead_ms), str(n), "") for n in range(1, 10)]
        self.delete = self._action("Delete the selected mark", self._on_delete, "Delete", "Delete the selected mark (undo brings it back)")
        self.undo = self._action("Undo", self.store.undo, "Ctrl+Z", "Take back the last change of the marks", repeat=True)
        self.redo = self._action("Redo", self.store.redo, ["Ctrl+Y", "Ctrl+Shift+Z"], "Do the change again that was taken back", repeat=True)
        self.go_to = self._action("Go to the selected mark", self._on_go_to, None, "Move the playhead to the start of the selected mark")
        self.export_csv = self._action("Export the marks as CSV...", self.export, None, "Save the marks as a spreadsheet file (CSV, opens in Excel)")
        self.edit_labels = self._action("Labels for the keys 1 to 9...", self._on_edit_labels, None, "Change the labels that the keys 1 to 9 give")
        self.every = [self.add_point, self.add_span, *self.labels, self.delete, self.undo, self.redo, self.go_to, self.export_csv, self.edit_labels]
        for sig in (store.selectionChanged, store.changed, store.historyChanged, store.statusChanged, store.presetsChanged):
            sig.connect(self.sync)
        self.sync()
        app = QCoreApplication.instance()
        if app is not None:                                    # the second line of defence: a program that ends without closing this window (app.quit()) still writes the marks
            app.aboutToQuit.connect(self.save_now)

    def _action(self, text, slot, shortcut, tip, repeat: bool = False) -> QAction:
        a = QAction(text, self)
        if shortcut:
            a.setShortcuts([QKeySequence(s) for s in (shortcut if isinstance(shortcut, list) else [shortcut])])
            a.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        a.setAutoRepeat(repeat)                                # a key held down is ONE mark (the repeats are ignored), as in the browser viewer
        if tip:
            a.setToolTip(tip)
            a.setStatusTip(tip)
        a.triggered.connect(lambda _checked=False, slot=slot: slot())
        return a

    def install(self, window: QWidget) -> None:
        for a in self.every:
            window.addAction(a)

    def sync(self) -> None:
        """Which actions can work now (a disabled shortcut does nothing and does not take the key: Delete still reaches a list that has the focus)."""
        s = self.store
        picked = s.get(s.selected) if s.selected else None
        for a in (self.add_point, self.add_span, self.export_csv):
            a.setEnabled(s.enabled)
        presets = s.presets()
        for n, a in enumerate(self.labels, 1):
            a.setEnabled(s.enabled and bool(presets[n - 1]))
            a.setText(f"Label {n}: {presets[n - 1]}" if presets[n - 1] else f"Label {n}: (empty)")
            a.setToolTip(f"Key {n}: give the selected mark this label (with none selected, mark the playhead with it)")
        self.delete.setEnabled(picked is not None and not is_generated(picked))
        self.go_to.setEnabled(picked is not None)
        self.undo.setEnabled(s.can_undo)
        self.redo.setEnabled(s.can_redo)
        self.edit_labels.setEnabled(True)

    # ---- the slots
    def _on_add_point(self) -> None:
        self.store.add_at(self.ctl.playhead_ms)

    def _on_add_span(self) -> None:
        self.store.add_at(self.ctl.playhead_ms, span=True)

    def _on_delete(self) -> None:
        if self.store.selected:
            self.store.delete(self.store.selected)

    def _on_go_to(self) -> None:
        it = self.store.get(self.store.selected) if self.store.selected else None
        if it is not None:
            self.ctl.seek_time(it["t0_ms"])

    def _on_edit_labels(self) -> None:
        dlg = LabelsDialog(self.store, self.window)
        self.labels_dialog = dlg
        if self.memory.stores:
            keep_window(dlg, self.memory, "dialogs/labels", place=False).restore()
        dlg.exec()

    def save_now(self, timeout: float = 3.0) -> bool:
        """What was typed into the form and not yet confirmed goes into the marks, and the marks into the file now (bounded by `timeout`, as MarkStore.flush). The window
        calls this when it closes and the application when it ends (aboutToQuit); safe to call twice and after the window is gone. True when everything is written."""
        try:
            panel = getattr(self.window, "marks_panel", None)
            if panel is not None:
                panel.apply_form()
            return self.store.flush(timeout)
        except RuntimeError:                                   # a Qt object of the window is already deleted: nothing is left to write from here
            return True

    def confirm_close(self, parent) -> bool:
        """The window is closing and the marks could not be written: True when the person wants to close anyway (they stay in memory only until then)."""
        text = f"The marks could not be saved ({self.store.state_text}). If you close the window now, the changes since the last save are lost."
        return bool(self.close_prompt(parent, text))

    @staticmethod
    def _ask_close(parent, text: str) -> bool:
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(QMessageBox.Icon.Warning, "Marks not saved", text, QMessageBox.StandardButton.NoButton, parent)
        close = box.addButton("Close anyway", QMessageBox.ButtonRole.DestructiveRole)
        stay = box.addButton("Stay", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(stay)
        box.exec()
        return box.clickedButton() is close

    def _ask_for_path(self, parent, name: str) -> str:
        start = self.memory.folder("marks_csv", QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or "")
        path, _ = QFileDialog.getSaveFileName(parent, "Save the marks as a CSV file", f"{start}/{name}" if start else name, "CSV files (*.csv);;All files (*)")
        return path

    def export(self) -> str:
        """Ask where to save, then write the CSV file (what the browser viewer's "Save notes" makes). Returns the path written, "" when nothing was written."""
        s = self.store
        path = self.save_dialog(self.window, CSV_NAME)
        if not path:
            return ""
        self.memory.remember_folder("marks_csv", path)
        panel = getattr(self.window, "marks_panel", None)
        if panel is not None:
            panel.apply_form()                                 # a label typed and not yet confirmed is in the file too
        try:
            data = s.csv_bytes()
        except (ValueError, OverflowError) as e:
            s.say("error", f"The file was not saved: {e}")
            return ""
        try:
            with open(path, "wb") as f:
                f.write(data)
        except OSError:
            s.say("error", "The file could not be saved there (no permission, or the drive is full or gone). Choose another place.")
            return ""
        s.say("info", f"Saved {s.count:,} mark{'s' if s.count != 1 else ''} to {path}. {zone_sentence(s)}")
        return str(path)


# ---------------------------------------------------------------------------------------------------------------------------------- the list
class MarksTableModel(QAbstractTableModel):
    HEADERS = ("Time", "Label", "Lane", "Note")

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else self.store.count

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def mark_at(self, row: int) -> dict | None:
        items = self.store.items()
        return items[row] if 0 <= row < len(items) else None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        it = self.mark_at(index.row()) if index.isValid() else None
        if it is None:
            return None
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return time_text(it)
            if col == 1:
                return it["label"] or NO_LABEL
            if col == 2:
                return it["lane"]
            first = it["note"].strip().splitlines()
            return first[0] if first else ""
        if role == Qt.ItemDataRole.ToolTipRole:
            lines = [it["label"] or NO_LABEL, time_text(it)]
            if it["note"]:
                lines.append(it["note"][:300])
            if is_generated(it):
                lines.append(READ_ONLY_TEXT)
            return "\n".join(lines)
        if role == Qt.ItemDataRole.ForegroundRole:
            t = theme.current()
            if is_generated(it) or (col == 1 and not it["label"]):
                return QColor(t.text_faint)
            return None
        if role == Qt.ItemDataRole.UserRole:
            return it["id"]
        return None

    def reload(self) -> None:
        self.beginResetModel()
        self.endResetModel()


class ElidedLabel(QLabel):
    """A one-line label whose text is cut in the middle to fit the width (a long folder name); the whole text is in the tool tip and in `full_text`."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.full_text = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

    def set_full_text(self, text: str) -> None:
        self.full_text = text
        self.setToolTip(text)
        self._fit()

    def _fit(self) -> None:
        self.setText(self.fontMetrics().elidedText(self.full_text, Qt.TextElideMode.ElideMiddle, max(20, self.width() - 4)))

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._fit()


class NoteEdit(QPlainTextEdit):
    """A text box that says `editingFinished` when it loses the focus or Ctrl + Return is pressed (a note is saved then, as one undo step)."""

    editingFinished = Signal()

    def focusOutEvent(self, ev) -> None:
        super().focusOutEvent(ev)
        self.editingFinished.emit()

    def keyPressEvent(self, ev) -> None:
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.editingFinished.emit()
            ev.accept()
            return
        super().keyPressEvent(ev)


class LabelsDialog(QDialog):
    """The nine labels of the keys 1 to 9 (kept in the settings of the window, not in the marks file)."""

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("Labels for the keys 1 to 9")
        lay = QVBoxLayout(self)
        hint = QLabel("Press a key while watching to mark the playhead with its label. With a mark selected, the key gives it that label. An empty label turns the key off.")
        hint.setWordWrap(True)
        hint.setProperty("role", "dim")
        lay.addWidget(hint)
        grid = QGridLayout()
        self.edits = []
        for i in range(9):
            e = QLineEdit()
            e.setMaxLength(200)
            e.setAccessibleName(f"Label for key {i + 1}")
            self.edits.append(e)
            grid.addWidget(QLabel(str(i + 1)), i, 0)
            grid.addWidget(e, i, 1)
        lay.addLayout(grid)
        row = QHBoxLayout()
        self.reset_button = QPushButton("Back to the standard labels")
        self.cancel_button = QPushButton("Cancel")
        self.save_button = QPushButton("Save")
        self.save_button.setProperty("primary", True)
        self.save_button.setDefault(True)
        row.addWidget(self.reset_button)
        row.addStretch(1)
        row.addWidget(self.cancel_button)
        row.addWidget(self.save_button)
        lay.addLayout(row)
        self.reset_button.clicked.connect(self._reset)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button.clicked.connect(self._save)
        self._fill(store.presets())
        self.setMinimumWidth(360)

    def _fill(self, labels) -> None:
        for e, text in zip(self.edits, labels):
            e.setText(text)

    def _reset(self) -> None:
        from .marks import DEFAULT_PRESETS
        self._fill(DEFAULT_PRESETS)

    def _save(self) -> None:
        self.store.set_presets([e.text() for e in self.edits])
        self.accept()


# ---------------------------------------------------------------------------------------------------------------------------------- the panel
class MarksPanel(PanelBody):
    def __init__(self, store, actions: MarksActions, ctl, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.store, self.actions, self.ctl = store, actions, ctl
        self._syncing = False
        self._form_item: dict | None = None
        self._tied: list = []                                    # (action, button): the button is enabled as its action is
        self._refresh_due = False
        self._keepers: list = []                                 # what keeps the sizes that the person drags (`remember`)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self.refresh)
        self.setMinimumWidth(290)
        s = theme.SPACING
        root = QVBoxLayout(self)
        root.setContentsMargins(s[1], s[1], s[1], s[1])
        root.setSpacing(s[1])

        top = QHBoxLayout()
        self.count_label = QLabel()
        self.count_label.setProperty("role", "caption")
        self.state_label = QLabel()
        self.state_label.setAccessibleName("Save state of the marks")
        self.state_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.state_label.setWordWrap(True)
        self.try_again = self._button("Try again", self._on_try_again, "Look at the folder again and save what is waiting")
        top.addWidget(self.count_label)
        top.addStretch(1)
        top.addWidget(self.state_label, 1)
        top.addWidget(self.try_again)
        root.addLayout(top)
        self.folder_label = ElidedLabel()
        self.folder_label.setProperty("role", "caption")
        root.addWidget(self.folder_label)

        bar = QGridLayout()
        bar.setSpacing(s[0])
        self.btn_add = self._button("Add mark", actions.add_point.trigger, "A: mark the playhead", action=actions.add_point)
        self.btn_span = self._button("Add 3 s", actions.add_span.trigger, "Shift + A: mark a stretch of 3 seconds", action=actions.add_span)
        self.btn_undo = self._button("Undo", actions.undo.trigger, "Ctrl + Z: take back the last change", action=actions.undo)
        self.btn_redo = self._button("Redo", actions.redo.trigger, "Ctrl + Y: do it again", action=actions.redo)
        self.btn_delete = self._button("Delete", actions.delete.trigger, "Delete: remove the selected mark", action=actions.delete)
        self.btn_export = self._button("Export...", actions.export_csv.trigger, "Save the marks as a spreadsheet file (CSV, opens in Excel)", action=actions.export_csv)
        self.btn_labels = self._button("Labels...", actions.edit_labels.trigger, "Change the labels of the keys 1 to 9", action=actions.edit_labels)
        for i, b in enumerate((self.btn_add, self.btn_span, self.btn_undo, self.btn_redo, self.btn_delete, self.btn_export, self.btn_labels)):
            bar.addWidget(b, i // 4, i % 4)
        root.addLayout(bar)

        self.model = MarksTableModel(store, self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(24)
        hh = self.table.horizontalHeader()
        hh.setStretchLastSection(True)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hh.resizeSection(0, 116)
        hh.resizeSection(1, 90)
        hh.resizeSection(2, 70)
        self.table.setMinimumHeight(64)
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.table.setAccessibleName("List of marks")
        self.table.setToolTip("Click a mark to go to it. Enter or a double click edits it. Delete removes it.")
        lower = PanelBody()                                      # under the list: the form of the selected mark, in a scroll area so that the panel can be low
        lower_box = QVBoxLayout(lower)
        lower_box.setContentsMargins(0, 0, s[1], 0)
        lower_box.setSpacing(s[1])
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setProperty("role", "dim")
        lower_box.addWidget(self.hint)
        self.form = QWidget()
        lower_box.addWidget(self.form)
        lower_box.addStretch(1)
        form = QVBoxLayout(self.form)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(s[0] + 1)
        self.label_combo = QComboBox()                           # the label: free text, or one of the nine presets (the same labels as the keys 1 to 9)
        self.label_combo.setEditable(True)
        self.label_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.label_edit = self.label_combo.lineEdit()
        self.label_edit.setMaxLength(200)
        self.label_edit.setPlaceholderText("Label (for example Sun)")
        self.label_combo.setAccessibleName("Label")
        self.label_combo.setToolTip("Type a label, or open the list for the labels of the keys 1 to 9")
        form.addLayout(self._row("Label", self.label_combo))
        self.lane_combo = QComboBox()
        self.lane_combo.setEditable(True)
        self.lane_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.lane_combo.lineEdit().setMaxLength(60)
        self.lane_combo.setAccessibleName("Lane")
        form.addLayout(self._row("Lane", self.lane_combo))
        self.start_edit = QLineEdit()
        self.start_edit.setAccessibleName("Start time")
        self.start_edit.setPlaceholderText("m:ss.mmm")
        self.start_here = self._button("Playhead", lambda: self._set_to_playhead("start"), "Set the start to the playhead")
        form.addLayout(self._row("Start", self.start_edit, self.start_here))
        self.has_end = QCheckBox("A stretch (has an end)")
        form.addWidget(self.has_end)
        self.end_edit = QLineEdit()
        self.end_edit.setAccessibleName("End time")
        self.end_edit.setPlaceholderText("m:ss.mmm")
        self.end_here = self._button("Playhead", lambda: self._set_to_playhead("end"), "Set the end to the playhead")
        form.addLayout(self._row("End", self.end_edit, self.end_here))
        self.note_edit = NoteEdit()
        self.note_edit.setAccessibleName("Note")
        self.note_edit.setPlaceholderText("Note (saved when you leave this box, or press Ctrl + Enter)")
        self.note_edit.setFixedHeight(60)
        form.addWidget(self.note_edit)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(lower)
        scroll.setMinimumHeight(64)
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.table)
        self.split.addWidget(scroll)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 1)
        root.addWidget(self.split, 1)

        self.table.selectionModel().currentRowChanged.connect(self._row_changed)
        self.table.activated.connect(lambda _i: self.focus_label())
        self.label_edit.editingFinished.connect(self._commit_label)
        self.label_combo.activated.connect(self._pick_preset)
        self.lane_combo.lineEdit().editingFinished.connect(self._commit_lane)
        self.lane_combo.activated.connect(lambda _i: self._commit_lane())
        self.start_edit.editingFinished.connect(self._commit_start)
        self.end_edit.editingFinished.connect(self._commit_end)
        self.has_end.clicked.connect(self._commit_has_end)
        self.note_edit.editingFinished.connect(self._commit_note)
        self.note_edit.textChanged.connect(self._limit_note)
        store.changed.connect(self.refresh_soon)
        store.selectionChanged.connect(self._select_in_table)
        store.selectionChanged.connect(self.refresh_soon)
        store.statusChanged.connect(self.refresh_state)
        store.presetsChanged.connect(self.refresh_presets)
        if thememgr is not None:
            thememgr.changed.connect(self._theme_changed)           # (a method, not a lambda: Qt lets go of it when this panel is deleted)
        app = QApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self._app_state)
        self.refresh_presets()
        self.refresh()

    # ---- the sizes that the person can drag
    def remember(self, memory: UiMemory) -> None:
        """The height of the list against the form and the widths of the list's columns (the last one takes what is left): as the person left them, and kept."""
        self._keepers = [keep_splitter(self.split, memory, "viewer/marks_split"),
                         keep_columns(self.table.horizontalHeader(), memory, "viewer/marks_columns", (0, 1, 2))]

    def flush_memory(self) -> None:
        """Write what waits to be written (the window is closing)."""
        for keeper in self._keepers:
            keeper.flush()

    # ---- small helpers
    def _button(self, text: str, slot, tip: str, action: QAction | None = None) -> QPushButton:
        b = QPushButton(text)
        b.setStyleSheet("padding: 3px 4px;")
        b.setToolTip(tip)
        b.clicked.connect(lambda _c=False: slot())
        if action is not None:                                  # enabled as the action is
            self._tied.append((action, b))
            action.changed.connect(self._sync_buttons)
            b.setEnabled(action.isEnabled())
        return b

    @staticmethod
    def _row(text: str, *widgets) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(theme.SPACING[0] + 2)
        lab = QLabel(text)
        lab.setProperty("role", "dim")
        lab.setMinimumWidth(38)
        row.addWidget(lab)
        row.addWidget(widgets[0], 1)
        for w in widgets[1:]:
            row.addWidget(w)
        return row

    # ---- refreshing (several changes in one turn of the event loop are shown once)
    def refresh_soon(self) -> None:
        if not self._refresh_due:
            self._refresh_due = True
            self._refresh_timer.start(0)                         # (a timer that belongs to this panel: it goes away with it)

    def refresh(self) -> None:
        self._refresh_due = False
        self._syncing = True
        try:
            self.model.reload()
            self._select_in_table()
        finally:
            self._syncing = False
        n = self.store.count
        self.count_label.setText(f"{n:,} mark{'s' if n != 1 else ''}")
        self.folder_label.set_full_text(self.store.file_note)
        lanes = self.store.lanes()
        if [self.lane_combo.itemText(i) for i in range(self.lane_combo.count())] != lanes:
            keep = self.lane_combo.currentText()
            self.lane_combo.blockSignals(True)
            self.lane_combo.clear()
            self.lane_combo.addItems(lanes)
            self.lane_combo.setEditText(keep)
            self.lane_combo.blockSignals(False)
        self.refresh_state()
        self.load_form()

    def _theme_changed(self, *_args) -> None:
        self.refresh_state()

    def _sync_buttons(self) -> None:
        for action, button in self._tied:
            button.setEnabled(action.isEnabled())

    def refresh_state(self, *_args) -> None:
        t = theme.current()
        state = self.store.state
        self.state_label.setText(self.store.state_text)
        bad = state in ("error", "off")
        self.state_label.setStyleSheet(f"color: {t.accent_text if bad else t.text_dim}; font-weight: {'600' if bad else '400'}; background: transparent;")
        self.state_label.setToolTip(self.store.state_text)
        self.try_again.setVisible(bad and not (state == "off" and self.store.reason.startswith("This recording has no identifier")))

    def refresh_presets(self) -> None:
        """The list under the label: the nine labels of the keys, each with its key number in front (what is put into the label is the label alone)."""
        text = self.label_combo.currentText()
        self.label_combo.blockSignals(True)
        self.label_combo.clear()
        self.label_combo.addItems([f"{n}   {label}" if label else f"{n}   (empty)" for n, label in enumerate(self.store.presets(), 1)])
        self.label_combo.setEditText(text)
        self.label_combo.blockSignals(False)

    def _pick_preset(self, index: int) -> None:
        labels = self.store.presets()
        label = labels[index] if 0 <= index < len(labels) else ""
        if label:
            self.label_combo.setEditText(label)
            self._commit_label()
        else:
            self.label_combo.setEditText(self._form_item["label"] if self._form_item else "")

    def _on_try_again(self) -> None:
        self.store.retry()
        self.refresh()

    def _app_state(self, state) -> None:
        if state == Qt.ApplicationState.ApplicationActive:      # back from the browser viewer or another window: the file may have new marks
            self.store.refresh_from_disk()

    # ---- the list and the selection
    def _select_in_table(self) -> None:
        row = self.store.index_of(self.store.selected) if self.store.selected else -1
        was, self._syncing = self._syncing, True
        try:
            if row < 0:
                self.table.clearSelection()
                self.table.setCurrentIndex(QModelIndex())
            elif self.table.currentIndex().row() != row:
                self.table.selectRow(row)
                self.table.scrollTo(self.model.index(row, 0))
        finally:
            self._syncing = was

    def _row_changed(self, current: QModelIndex, _previous) -> None:
        if self._syncing or not current.isValid():
            return
        it = self.model.mark_at(current.row())
        if it is None:
            return
        self.store.select(it["id"])
        self.ctl.seek_time(it["t0_ms"])                          # a click on a mark in the list goes to it

    def focus_label(self) -> None:
        """Put the cursor in the label of the selected mark (for "edit this mark")."""
        if self.form.isEnabled():
            self.label_edit.setFocus(Qt.FocusReason.OtherFocusReason)
            self.label_edit.selectAll()

    # ---- the form of the selected mark
    def load_form(self) -> None:
        s = self.store
        it = s.get(s.selected) if s.selected else None
        if it == self._form_item and (it is not None or self.hint.text()):
            self._set_form_state(it)
            return
        self._form_item = it
        widgets = (self.label_edit, self.lane_combo, self.start_edit, self.end_edit, self.has_end, self.note_edit)
        for w in widgets:
            w.blockSignals(True)
        try:
            if it is None:
                self.label_edit.clear()
                self.lane_combo.setEditText("")
                self.start_edit.clear()
                self.end_edit.clear()
                self.has_end.setChecked(False)
                self.note_edit.clear()
            else:
                self.label_edit.setText(it["label"])
                self.lane_combo.setEditText(it["lane"])
                self.start_edit.setText(format_time(it["t0_ms"]))
                self.end_edit.setText("" if it["t1_ms"] is None else format_time(it["t1_ms"]))
                self.has_end.setChecked(it["t1_ms"] is not None)
                self.note_edit.setPlainText(it["note"])
        finally:
            for w in widgets:
                w.blockSignals(False)
        self._set_form_state(it)

    def _set_form_state(self, it) -> None:
        s = self.store
        if not s.enabled:
            self.hint.setText(s.reason or "The marks are off.")
        elif it is None:
            self.hint.setText("Select a mark to edit it. Press A to mark the playhead, Shift + A for a stretch of 3 seconds.")
        elif is_generated(it):
            self.hint.setText(READ_ONLY_TEXT)
        else:
            self.hint.setText("")
        self.hint.setVisible(bool(self.hint.text()))
        editable = s.enabled and it is not None and not is_generated(it)
        self.form.setEnabled(editable)
        self.end_edit.setEnabled(editable and it["t1_ms"] is not None)
        self.end_here.setEnabled(editable and it["t1_ms"] is not None)

    def _target(self) -> str | None:
        it = self._form_item
        return it["id"] if it is not None and not is_generated(it) and self.store.get(it["id"]) is not None else None

    def _commit_label(self) -> None:
        ident = self._target()
        if ident:
            self.store.edit(ident, label=self.label_edit.text())

    def _commit_lane(self) -> None:
        ident = self._target()
        if ident:
            text = self.lane_combo.currentText().strip()
            self.store.edit(ident, lane=text if text else DEFAULT_LANE)

    def _read_time(self, edit: QLineEdit, what: str) -> float | None:
        ms = parse_time(edit.text())
        if ms is None:
            self.store.say("warn", f"The {what} time could not be read. Write it like 1:23.456 (minutes:seconds) or 83.456 (seconds).")
        return ms

    def _commit_start(self) -> None:
        ident = self._target()
        if not ident:
            return
        ms = self._read_time(self.start_edit, "start")
        it = self.store.get(ident)
        if ms is not None and it is not None:
            if it["t1_ms"] is not None and ms > it["t1_ms"]:
                self.store.edit(ident, t0_ms=ms, t1_ms=ms)
            else:
                self.store.edit(ident, t0_ms=ms)
        self._form_item = None
        self.load_form()

    def _commit_end(self) -> None:
        ident = self._target()
        if not ident:
            return
        ms = self._read_time(self.end_edit, "end")
        it = self.store.get(ident)
        if ms is not None and it is not None and it["t1_ms"] is not None:
            self.store.edit(ident, t1_ms=max(ms, it["t0_ms"]))
        self._form_item = None
        self.load_form()

    def _commit_has_end(self, checked: bool) -> None:
        ident = self._target()
        if not ident:
            return
        it = self.store.get(ident)
        if it is None:
            return
        if checked:
            end = min(self.store.duration_ms, it["t0_ms"] + DEFAULT_SPAN_MS)
            if end <= it["t0_ms"]:
                self.store.say("warn", "There is no room for a stretch after this time. Move the start earlier first.")
                self.has_end.setChecked(False)
                return
            self.store.edit(ident, t1_ms=end)
        else:
            self.store.edit(ident, t1_ms=None)
        self._form_item = None
        self.load_form()

    def _commit_note(self) -> None:
        ident = self._target()
        if ident:
            self.store.edit(ident, note=self.note_edit.toPlainText())

    def _limit_note(self) -> None:
        text = self.note_edit.toPlainText()
        if len(text) > NOTE_LIMIT:
            self.note_edit.blockSignals(True)
            self.note_edit.setPlainText(text[:NOTE_LIMIT])
            self.note_edit.moveCursor(QTextCursor.MoveOperation.End)
            self.note_edit.blockSignals(False)
            self.store.say("warn", f"A note can hold at most {NOTE_LIMIT:,} characters; the rest was cut off.")

    def _set_to_playhead(self, which: str) -> None:
        ident = self._target()
        if not ident:
            return
        ms = self.ctl.playhead_ms
        it = self.store.get(ident)
        if it is None:
            return
        if which == "start":
            self.store.edit(ident, t0_ms=ms, t1_ms=(max(ms, it["t1_ms"]) if it["t1_ms"] is not None else None))
        elif it["t1_ms"] is not None:
            self.store.edit(ident, t1_ms=max(ms, it["t0_ms"]))
        self._form_item = None
        self.load_form()

    def apply_form(self) -> bool:
        """Put what was typed into the form and not yet confirmed (Enter, or leaving the field) into the mark now, as ONE undo step; True when the mark changed. The window
        calls this before it writes the marks at close (the focus-out that would confirm the field comes after the write, and the program ends before the delayed save
        fires). Only a field that differs from what the form was filled with is taken: the times are shown rounded to the millisecond, and writing them back would change a
        mark that nobody touched."""
        it, ident = self._form_item, self._target()
        if it is None or not ident:
            return False
        changes: dict = {}
        if self.label_edit.text() != it["label"]:
            changes["label"] = self.label_edit.text()
        lane = self.lane_combo.currentText()
        if lane != it["lane"]:
            changes["lane"] = lane.strip() or DEFAULT_LANE
        if self.start_edit.text() != format_time(it["t0_ms"]):
            ms = self._read_time(self.start_edit, "start")
            if ms is not None:
                changes["t0_ms"] = ms
        if it["t1_ms"] is not None and self.end_edit.text() != format_time(it["t1_ms"]):
            ms = self._read_time(self.end_edit, "end")
            if ms is not None:
                changes["t1_ms"] = ms
        if self.note_edit.toPlainText() != it["note"]:
            changes["note"] = self.note_edit.toPlainText()
        now = self.store.get(ident)
        if not changes or now is None:
            return False
        if now["t1_ms"] is not None and ("t0_ms" in changes or "t1_ms" in changes):         # the rules of the two fields: an end before the start is the start, and a start after the end drags it along
            changes["t1_ms"] = max(changes.get("t1_ms", now["t1_ms"]), changes.get("t0_ms", now["t0_ms"]))
        done = self.store.edit(ident, **changes)
        return done is not None and done is not now
