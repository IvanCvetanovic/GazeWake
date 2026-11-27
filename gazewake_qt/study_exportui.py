"""The two questions before the table of a study is exported: for which program (the dialog `ExportDialog`) and under which name (the save dialog of Qt).
Nothing is written here; the study window does the export on a worker thread (study_jobs.export_table).

    style = ask_style(parent, excel_preferred(), memory)         -> "excel", "standard" or None (cancelled)
    path = choose_save(parent, start_path(study_root, folder))   -> a file name, or "" (cancelled)

With a `memory` (ui_memory.UiMemory) the dialog comes with the size that the person gave it the last time. Which kind was chosen and where the table was
saved is remembered by the study window.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QLocale, QStandardPaths, Qt
from PySide6.QtWidgets import QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QLabel, QPushButton, QRadioButton, QVBoxLayout, QWidget

from . import icons, theme
from .study_jobs import default_export_name
from .ui_memory import keep_window

__all__ = ["ExportDialog", "ask_style", "choose_save", "excel_preferred", "start_path", "documents_folder", "EXCEL_CHOICE", "STANDARD_CHOICE", "EXPORT_INTRO"]

EXCEL_CHOICE = "For Excel on this computer (semicolons, decimal comma)"
STANDARD_CHOICE = "For R, Python and others (commas, decimal point)"
EXPORT_INTRO = ("One table for all participants, one row for each participant and minute, saved as a CSV file with a file of notes beside it. The files of the "
                "study are never changed.")
FILE_FILTER = "CSV table (*.csv)"


def excel_preferred() -> bool:
    """Is a decimal comma the habit of this computer? Then Excel reads the "excel" kind of file correctly."""
    return QLocale().decimalPoint() == ","


def documents_folder() -> str:
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or os.path.expanduser("~")


def start_path(root, folder: str = "") -> str:
    """The name that the save dialog starts with: "<study folder name> per minute.csv" in `folder` (where a table was saved the last time), without one in the
    Documents folder."""
    return os.path.join(folder or documents_folder(), default_export_name(root))


class ExportDialog(QDialog):
    """For which program the table is. `style_chosen()` is "excel" or "standard"."""

    def __init__(self, excel: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ExportDialog")
        self.setWindowTitle("GazeWake - export table")
        self.setWindowIcon(icons.app_icon())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SPACING[3], theme.SPACING[2], theme.SPACING[3], theme.SPACING[2])
        lay.setSpacing(theme.SPACING[1])
        self.heading = QLabel("Export the table")
        self.heading.setProperty("role", "title")
        lay.addWidget(self.heading)
        self.intro = QLabel(EXPORT_INTRO)
        self.intro.setWordWrap(True)
        lay.addWidget(self.intro)
        self.excel_btn = QRadioButton(EXCEL_CHOICE)
        self.standard_btn = QRadioButton(STANDARD_CHOICE)
        self.group = QButtonGroup(self)
        for button in (self.excel_btn, self.standard_btn):
            self.group.addButton(button)
            lay.addWidget(button)
        (self.excel_btn if excel else self.standard_btn).setChecked(True)
        row = QHBoxLayout()
        row.setSpacing(theme.SPACING[1])
        row.addStretch(1)
        self.next_btn = QPushButton("Choose where to save...")
        self.next_btn.setProperty("primary", True)
        self.next_btn.setDefault(True)
        self.next_btn.clicked.connect(self.accept)
        row.addWidget(self.next_btn)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        row.addWidget(self.cancel_btn)
        lay.addSpacing(theme.SPACING[0])
        lay.addLayout(row)
        self.setMinimumWidth(460)
        t = theme.current()
        self.setStyleSheet(                                      # the radio buttons would hardly be seen in the dark theme without a rule of their own
            f"QPushButton:focus {{ border: 2px solid {t.text}; }}"
            f"QRadioButton::indicator {{ width: 12px; height: 12px; border: 1px solid {t.text_dim}; border-radius: 7px; background: {t.panel}; }}"
            f"QRadioButton::indicator:checked {{ border: 1px solid {t.accent_text}; background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, "
            f"fy:0.5, stop:0 {t.accent_text}, stop:0.55 {t.accent_text}, stop:0.68 {t.panel}, stop:1 {t.panel}); }}"
            f"QRadioButton::indicator:focus {{ border: 2px solid {t.text}; }}")

    def style_chosen(self) -> str:
        return "excel" if self.excel_btn.isChecked() else "standard"

    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ShortcutOverride:
            ev.accept()                                          # the keys stay here, never in a shortcut of an open viewer
            return True
        return super().event(ev)

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        if not ev.spontaneous():
            (self.excel_btn if self.excel_btn.isChecked() else self.standard_btn).setFocus(Qt.FocusReason.TabFocusReason)


def ask_style(parent: QWidget | None, excel: bool, memory=None) -> str | None:
    """The question for which program the table is; None when the person closed it. `memory` keeps the size of the dialog."""
    dialog = ExportDialog(excel, parent)
    if memory is not None and memory.stores:
        keep_window(dialog, memory, "dialogs/export", place=False).restore()
    try:
        return dialog.style_chosen() if dialog.exec() == QDialog.DialogCode.Accepted else None
    finally:
        dialog.deleteLater()


def choose_save(parent: QWidget | None, start: str) -> str:
    """Qt's save dialog, starting at `start`; "" when the person closed it. A name typed without an ending gets ".csv" before the dialog asks whether an
    existing file may be replaced."""
    dialog = QFileDialog(parent, "Save the table", os.path.dirname(start), FILE_FILTER)
    try:
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setFileMode(QFileDialog.FileMode.AnyFile)
        dialog.setDefaultSuffix("csv")
        dialog.selectFile(os.path.basename(start))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return ""
        chosen = dialog.selectedFiles()
        return chosen[0] if chosen else ""
    finally:
        dialog.deleteLater()
