"""The Qt application, the font and the theme switch: `ThemeManager` applies a theme (light, dark, follow the system) to the whole program at run time, without a
restart; custom painted widgets connect to its `changed` signal. Also `prepare_offscreen` for headless runs (screenshots, tests).
"""
from __future__ import annotations

import os

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from . import theme

__all__ = ["prepare_offscreen", "make_app", "ThemeManager", "OFFSCREEN_FONT_DIRS", "SELFTEST_SCREEN", "selftest_screen"]

OFFSCREEN_FONT_DIRS = ("{WINDIR}/Fonts", "/usr/share/fonts", "/Library/Fonts", "/System/Library/Fonts")


SELFTEST_SCREEN = "2560x1440"           # the virtual screen of the headless self test and its screenshots (`--screen` or GAZEWAKE_QT_SCREEN say another); `prepare_offscreen` itself has none


def selftest_screen(screen: str | None = None) -> str:
    """The virtual screen the self test and its screenshots use: what the caller asks for (`--screen`), else the environment variable GAZEWAKE_QT_SCREEN, else SELFTEST_SCREEN."""
    return screen or os.environ.get("GAZEWAKE_QT_SCREEN") or SELFTEST_SCREEN


def prepare_offscreen(screen: str | None = None) -> None:
    """Call BEFORE the QApplication exists. Selects the headless platform and, because that platform finds no fonts by itself (text would not draw), points it at
    the system's font folder. Offscreen text is therefore drawn with whatever fonts that folder holds; it is not what a person sees on a real screen.

    `screen`: the virtual screen the windows are fitted to ("2560x1440", "1366x768@1.5": see screens.parse_screen_spec), put into the environment variable
    GAZEWAKE_QT_SCREEN; what the caller asks for wins over what the variable held. Without it the variable is left as it is: windows are fitted to the screen it names when it
    is set, else to the platform's own screen (a fixed 800 x 800, which says nothing about a laptop). A run that opens windows of 1480 x 940 and wants them left alone, a test
    or the self test, asks for a big screen itself; a run that wants to see what a small screen does asks for that one."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if screen:
        os.environ["GAZEWAKE_QT_SCREEN"] = str(screen)
    if not os.environ.get("QT_QPA_FONTDIR"):
        for d in OFFSCREEN_FONT_DIRS:
            d = d.replace("{WINDIR}", os.environ.get("WINDIR", "C:/Windows")).replace("\\", "/")
            if os.path.isdir(d):
                os.environ["QT_QPA_FONTDIR"] = d
                break


def make_app(argv=None) -> QApplication:
    """The one QApplication (made when there is none, else the existing one: a bare QCoreApplication cannot be used for widgets)."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(list(argv) if argv is not None else ["gazewake-qt"])
    app.setStyle("Fusion")                                          # one look on every platform; the style sheet and palette do the rest
    app.setApplicationName("GazeWake")
    app.setOrganizationName("GazeWake")
    return app


def ui_font() -> QFont:
    family = theme.choose_font_family(QFontDatabase.families(), QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family())
    f = QFont(family)
    f.setPixelSize(theme.FONT_PX["body"])
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return f


class ThemeManager(QObject):
    """Owns the theme of the program. `choice` is 'light', 'dark' or 'system'; `name` is what is shown ('light' or 'dark'). `set_choice` re-applies the style
    sheet and the palette to the running program and emits `changed(name)`. 'system' follows the operating system's colour scheme (Qt 6.5+), and a change of
    that scheme while the program runs. Where Qt cannot tell (the headless platform) the system is taken as light.

    Qt gives back from `QStyleHints.colorScheme()` the scheme that the program itself set with `setColorScheme` (a fixed light or dark choice, so that the native title
    bar follows), as if the system had said it. So the manager lifts its own override FIRST whenever the choice is 'system' and only then asks what the system says;
    with a fixed choice it never asks. (`ThemeManager` asks `app.styleHints()` every time, so a test can hand it a double.)"""

    changed = Signal(str)

    def __init__(self, app: QApplication, choice: str = "system", parent: QObject | None = None):
        super().__init__(parent)
        self.app = app
        self._choice = choice if choice in theme.THEME_CHOICES else "system"
        self._busy = False
        self.name = "light"
        self.tokens = theme.LIGHT
        self.stylesheet = ""
        app.setFont(ui_font())
        try:
            app.styleHints().colorSchemeChanged.connect(self._system_changed)
        except (AttributeError, RuntimeError):
            pass
        self.apply()

    @property
    def choice(self) -> str:
        return self._choice

    def system_is_dark(self) -> bool | None:
        """What the system says now (True: dark, False: light, None: it does not say). Only meaningful while the program's own override is lifted (see above)."""
        try:
            scheme = self.app.styleHints().colorScheme()
        except AttributeError:
            return None
        if scheme == Qt.ColorScheme.Dark:
            return True
        if scheme == Qt.ColorScheme.Light:
            return False
        return None

    def set_choice(self, choice: str) -> None:
        if choice not in theme.THEME_CHOICES:
            raise ValueError(f"unknown theme choice {choice!r}; use one of {theme.THEME_CHOICES}")
        self._choice = choice
        self.apply()

    def _system_changed(self, *_args) -> None:
        if self._choice == "system" and not self._busy:
            self.apply()

    def apply(self) -> None:
        self._busy = True
        try:
            if self._choice == "system":                            # lift our own override first: only then does colorScheme() tell what the SYSTEM says
                try:
                    self.app.styleHints().setColorScheme(Qt.ColorScheme.Unknown)
                except (AttributeError, RuntimeError):
                    pass
            name = theme.resolve(self._choice, self.system_is_dark() if self._choice == "system" else None)
            t = theme.tokens_for(name)
            theme.set_current(t)
            self.name, self.tokens = name, t
            self.stylesheet = theme.build_stylesheet(t)
            self.app.setPalette(theme.build_palette(t))
            self.app.setStyleSheet(self.stylesheet)
            if self._choice != "system":
                try:                                                # makes the native title bar and dialogs follow a fixed choice, where the platform can (Qt 6.8+)
                    self.app.styleHints().setColorScheme(Qt.ColorScheme.Light if self._choice == "light" else Qt.ColorScheme.Dark)
                except (AttributeError, RuntimeError):
                    pass
        finally:
            self._busy = False
        self.changed.emit(self.name)
