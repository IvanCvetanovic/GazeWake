"""The main window of the Qt prototype: a QMainWindow whose panels are QDockWidgets (Scene video, Signals timeline, Signals list, Map, Playback bar, and a hidden
second Scene video). Panels can be dragged around, tabbed, floated and shown again from the View menu; nested docks are allowed. The layout can be saved, restored
and reset (QMainWindow.saveState and restoreState, kept in a local settings file). One `Controller` (one decoder, one clock) feeds every video view: the one in
its dock, the one in the second dock (floating) and the ones in separate top-level windows.

Keys (application wide, so they also work in a floating panel and in a second window):
    Space          play or pause (not while a signal check row has the focus: there Space toggles the row)
    Left, Right    one frame back or forward (the video pauses)
    Shift+Left, Shift+Right    one second back or forward
    Home           show the whole recording in the timeline

`LoadWindow` and `Launcher` open a recording without freezing anything: the tables are read on a worker thread (loader.py) while a small window shows the progress;
when they are read the main window is made from the result.

WHAT COMES BACK at the next start (all of it in the settings file, `LayoutSettings`; nothing without one): what the person changes is remembered by itself
(viewer_memory.py: the arrangement of the panels and windows used the last time, the gaze ring and trail, the speed, the ticked tracks, the map's choices, the sizes in
the Marks panel, the folders of the file choosers). "Save layout" keeps a favourite arrangement apart from that, which "Restore layout" brings back at any time.

SCREENS (screens.py holds the rules as pure functions; this module only turns QScreens into `screens.ScreenInfo` and moves windows). A window is always put inside the
usable area of a screen that exists NOW: the size is kept when it fits, else cut; a saved place on a screen that was unplugged comes back on the primary screen; a layout that
needs more room than the screen has is replaced by the compact layout (the video and the timeline side by side, no tool bar, slim title bars; `apply_default_layout`,
`ensure_fits`). `fit_to_screen` is what the start path does for the default layout and size, `restore_startup` the precedence arrangement used the last time, then saved
layout, then saved place, then defaults. A second monitor: a new video window and a floating panel open on the other screen, "View > Move video window to screen" lists the screens (only when there is
more than one), F11 makes a window fill its screen, and the screens that come and go (`QGuiApplication.screenAdded / screenRemoved / primaryScreenChanged`, a screen whose
size or scale changes) move the windows at once. Only one screen was ever tried (fake screen lists and the offscreen platform's JSON screens in the tests).
"""
from __future__ import annotations

import base64
import binascii
import functools
import hashlib

from PySide6.QtCore import QByteArray, QElapsedTimer, QEvent, QObject, QPoint, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QDockWidget, QHBoxLayout, QLabel, QLayout, QMainWindow, QMenu, QProgressBar, QPushButton, QSizePolicy, QTabBar, QTabWidget, QToolBar,
                               QToolButton, QVBoxLayout, QWidget)

from . import icons, screens, theme
from .appearance import ThemeManager
from .controller import SPEEDS, Controller
from .loader import Loader
from .map_panel import MapPanel
from .marks import MarkStore
from .marks_panel import MarksActions, MarksPanel
from .panels import DockTitleBar, PanelBody, PlaybackBar, SignalsPanel
from .scale import format_time
from .timeline import MIN_TRACK_H, TimelineView
from .ui_memory import UiMemory, margins_of, place_from_data, place_to_data, real_screen_infos, screen_infos
from .ui_memory import from_qrect as _rect
from .ui_memory import to_qrect as _qrect
from .video_view import VideoView
from .viewer_memory import ViewerMemory

__all__ = ["MainWindow", "VideoWindow", "LoadWindow", "Launcher", "LayoutSettings", "STATE_VERSION", "DOCK_TITLES", "DEFAULT_WINDOW_SIZE", "screen_infos", "resolve_theme_choice", "margins_of"]

STATE_VERSION = 1
DEFAULT_WINDOW_SIZE = QSize(1480, 940)
DOCK_TITLES = {"video": "Scene video", "video2": "Scene video 2", "timeline": "Signals timeline", "signals": "Signals", "map": "Map", "playback": "Playback", "marks": "Marks"}


COMPACT_VIDEO_MIN = QSize(180, 110)                       # the smallest scene video of the compact layout (the standard layout keeps the video view's own 240 x 160)
STANDARD_VIDEO_MIN = QSize(240, 160)
COMPACT_MIN_TRACK_H = 16                                  # the least height of one signal track in the compact layout (the timeline's own minimum is timeline.MIN_TRACK_H, 50)
STANDARD_MIN_TRACK_H = MIN_TRACK_H                        # ... and in the standard layout (50: enough for the name, the value under the playhead and a readable curve)
SIDE_PANEL_W = 230                                      # the width of the signals / map tabs at the left of the compact layout, where the screen is wide enough
MAX_SAVED_WINDOWS = 8                                     # the extra video windows that a saved layout remembers
TIMELINE_DEFAULT_H = 346                                  # the height asked for the timeline dock of the standard layout (never less than the dock's own minimum, which follows its rows)
PLAYBACK_DEFAULT_H = 96                                   # the height asked for the playback dock of the standard layout
CHROME_ALLOWANCE = 150                                    # what the standard layout leaves out of the window's height when it asks for the video: menu, tool bar, status bar and the separators
LAYOUT_CHOICES = ("auto", "standard", "compact")           # the View menu's choice of default layout: by the screen (the default), or this one on any screen (remembered in the settings file)
STATE_KEPT_MS = 1000                                       # well after Qt has dropped a state that it kept for a window about to be maximised (0.15 s after the window got its size)
ARRANGEMENT = "viewer/arrangement"                         # the arrangement used the last time (under ui_memory's "ui/"): one value, so that it is always whole
MAX_STATE_TEXT = 350_000                                   # the longest saved state of the panels that is read back


def _truthy(v) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes")


def resolve_theme_choice(cli_theme, settings) -> tuple:
    """(choice, source): the theme the program starts with. The precedence is explicit: the command line (`--theme`), then the saved settings, then "system"; a value that
    is not a theme is passed over to the next. `source` is "command line", "saved settings" or "default"."""
    saved = settings.saved_theme() if settings is not None else None
    return screens.pick_first_valid([("command line", cli_theme), ("saved settings", saved)], valid=theme.THEME_CHOICES, default="system")


class LayoutSettings:
    """The local settings file (INI) with the saved layout, the place of the window, the theme choice and what the program remembers by itself (`memory`,
    ui_memory.py; the arrangement used the last time)."""

    def __init__(self, path):
        self.path = str(path)
        self.q = QSettings(self.path, QSettings.Format.IniFormat)
        self.memory = UiMemory(self.q)

    def save_layout(self, state: QByteArray, geometry: QByteArray, place: dict | None = None, windows: list | None = None, mode: str = "standard") -> None:
        self.q.setValue("layout/state", state)
        self.q.setValue("layout/geometry", geometry)
        self.q.setValue("layout/version", STATE_VERSION)
        self.q.setValue("layout/mode", mode)
        self._write_place("layout", place)
        if windows is not None:
            self.save_windows(windows)
        self.q.sync()

    def load_layout(self):
        """(state, geometry) of the saved layout, or None. A layout saved by an OLDER version of the program (a smaller layout version number) is still returned: Qt
        restores the panels it knows and leaves the others where they are; a layout of a NEWER version, or no number at all, is not."""
        state = self.memory.raw("layout/state")
        if not isinstance(state, QByteArray) or state.isEmpty() or not 1 <= self.layout_version() <= STATE_VERSION:
            return None
        geo = self.memory.raw("layout/geometry")
        return state, geo if isinstance(geo, QByteArray) else QByteArray()

    def layout_version(self) -> int:
        try:
            return int(self.memory.raw("layout/version", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            return 0

    def layout_mode(self) -> str:
        return "compact" if str(self.memory.raw("layout/mode", "standard")) == "compact" else "standard"

    def layout_choice(self) -> str:
        """The View menu's choice of default layout: "auto" (by the screen; also what a missing or damaged value means), "standard" or "compact"."""
        v = str(self.memory.raw("layout/choice", "auto"))
        return v if v in LAYOUT_CHOICES else "auto"

    def set_layout_choice(self, choice: str) -> None:
        self.q.setValue("layout/choice", choice if choice in LAYOUT_CHOICES else "auto")
        self.q.sync()

    def map_tiles_on(self) -> bool:
        """Whether the person switched the street map (OpenStreetMap behind the route) on; off unless they did."""
        return str(self.memory.raw("map/street_map", "false")).lower() in ("true", "1")

    def set_map_tiles_on(self, on: bool) -> None:
        self.q.setValue("map/street_map", bool(on))
        self.q.sync()

    def save_window(self, geometry: QByteArray, place: dict | None = None) -> None:
        """The place, size, maximised state and screen of the window (saved when it closes, apart from the layout)."""
        self.q.setValue("window/geometry", geometry)
        self._write_place("window", place)
        self.q.sync()

    def load_window(self):
        geo = self.memory.raw("window/geometry")
        return geo if isinstance(geo, QByteArray) and not geo.isEmpty() else None

    def load_place(self, prefix: str = "window") -> dict | None:
        """The window's place as plain values ({"rect", "screen", "screen_geometry", "maximized", "dpr"}), None when none is saved or it cannot be read."""
        return self._read_place(prefix)

    def _write_place(self, prefix: str, place: dict | None) -> None:
        if not place or place.get("rect") is None:
            return
        q = self.q
        q.setValue(f"{prefix}/rect", screens.rect_to_text(place["rect"]))
        q.setValue(f"{prefix}/screen", str(place.get("screen") or ""))
        sg = place.get("screen_geometry")
        q.setValue(f"{prefix}/screen_geometry", screens.rect_to_text(sg) if sg is not None else "")
        q.setValue(f"{prefix}/maximized", bool(place.get("maximized")))
        q.setValue(f"{prefix}/dpr", float(place.get("dpr") or 1.0))

    def _read_place(self, prefix: str) -> dict | None:
        q = self.memory.raw
        rect = screens.rect_from_text(q(f"{prefix}/rect", ""))
        if rect is None:
            return None
        try:
            dpr = float(q(f"{prefix}/dpr", 1.0) or 1.0)
        except (TypeError, ValueError, OverflowError):
            dpr = 1.0
        return {"rect": rect, "screen": str(q(f"{prefix}/screen", "") or ""), "screen_geometry": screens.rect_from_text(q(f"{prefix}/screen_geometry", "")),
                "maximized": _truthy(q(f"{prefix}/maximized", False)), "dpr": dpr}

    def save_windows(self, places: list) -> None:
        """The extra video windows (their places) that the saved layout remembers."""
        self.q.remove("windows")
        places = [p for p in places if p and p.get("rect") is not None][:MAX_SAVED_WINDOWS]
        self.q.setValue("windows/size", len(places))
        for i, p in enumerate(places, 1):
            self._write_place(f"windows/{i}", p)
        self.q.sync()

    def load_windows(self) -> list:
        try:
            n = min(MAX_SAVED_WINDOWS, max(0, int(self.memory.raw("windows/size", 0) or 0)))
        except (TypeError, ValueError, OverflowError):
            n = 0
        return [p for p in (self._read_place(f"windows/{i}") for i in range(1, n + 1)) if p is not None]

    def save_last(self, record: dict) -> None:
        """The arrangement used the last time (viewer_memory.py), apart from the saved layout: {"kind": "saved" or "default", "mode", "state" (the bytes of saveState;
        "state_version" when it is not this program's), "place", "windows" (the places of the extra video windows)}."""
        state = bytes(record.get("state") or b"")
        self.memory.put_data(ARRANGEMENT, {
            "kind": record["kind"], "mode": record["mode"], "state": base64.b64encode(state).decode("ascii"), "sum": hashlib.sha256(state).hexdigest(),
            "state_version": int(record.get("state_version") or STATE_VERSION), "place": place_to_data(record["place"]),
            "windows": [place_to_data(p) for p in record.get("windows") or [] if p and p.get("rect") is not None][:MAX_SAVED_WINDOWS]})

    def newer_last(self) -> bool:
        """Was the arrangement used the last time written by a program with a NEWER version of the panels? (It is ignored here.)"""
        data = self.memory.get_data(ARRANGEMENT, kind=dict)
        version = data.get("state_version") if data is not None else None
        return type(version) is int and version > STATE_VERSION

    def load_last(self) -> dict | None:
        """The arrangement used the last time as `save_last` takes it, None when there is none or it cannot be trusted: damaged, or of a NEWER version of the panels.
        One of an older version is returned, like a saved layout (`load_layout`)."""
        data = self.memory.get_data(ARRANGEMENT, kind=dict)
        if data is None:
            return None
        kind, mode, place, windows = data.get("kind"), data.get("mode"), place_from_data(data.get("place")), data.get("windows")
        if kind not in ("saved", "default") or mode not in ("standard", "compact") or place is None or not isinstance(windows, list):
            return None
        record = {"kind": kind, "mode": mode, "place": place, "state": b"", "state_version": STATE_VERSION,
                  "windows": [p for p in (place_from_data(w) for w in windows[:MAX_SAVED_WINDOWS]) if p is not None]}
        if kind == "default":
            return record
        version, text = data.get("state_version"), data.get("state")
        if type(version) is not int or not 1 <= version <= STATE_VERSION or not isinstance(text, str) or not 0 < len(text) <= MAX_STATE_TEXT:
            return None
        try:
            state = base64.b64decode(text.encode("ascii"), validate=True)
        except (UnicodeEncodeError, binascii.Error, ValueError):
            return None
        if hashlib.sha256(state).hexdigest() != data.get("sum"):      # Qt is never given bytes that were changed in the file
            return None
        record["state"], record["state_version"] = state, version
        return record

    def saved_theme(self):
        """The theme choice in the file, or None when there is none or it is not a theme."""
        v = self.memory.raw("appearance/theme")
        return str(v) if v is not None and str(v) in theme.THEME_CHOICES else None

    def theme_choice(self, default: str = "system") -> str:
        v = str(self.memory.raw("appearance/theme", default))
        return v if v in theme.THEME_CHOICES else default

    def set_theme_choice(self, choice: str) -> None:
        self.q.setValue("appearance/theme", choice)
        self.q.sync()


class EmptyCentral(PanelBody):
    """The central widget: invisible while panels fill the window, a hint when every panel is hidden."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(0, 0)
        lay = QVBoxLayout(self)
        lay.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        lab = QLabel("All panels are hidden.\nShow them again from the View menu.")
        lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lab.setProperty("role", "dim")
        lay.addWidget(lab)

    def sizeHint(self) -> QSize:                       # no size of its own: the panels take the whole window
        return QSize(0, 0)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 0)


class VideoWindow(QWidget):
    """A scene video in its own top-level window (for a second monitor): another subscriber of the same controller, so it shows the same picture at the same time
    from the same decoder."""

    closed = Signal(object)

    def __init__(self, controller: Controller, thememgr: ThemeManager, title: str = "Scene video", parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(f"GazeWake  –  {title}")
        self.setWindowIcon(icons.app_icon())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.view = VideoView(controller, thememgr, title="")
        lay.addWidget(self.view)
        self.resize(760, 580)
        self.screens_provider = screen_infos                     # the main window hands over its own (a test hands over fake screens)
        self.act_fullscreen = QAction("Full screen", self)
        self.act_fullscreen.setShortcut(QKeySequence("F11"))
        self.act_fullscreen.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        self.act_fullscreen.triggered.connect(lambda _c=False: self.toggle_full_screen())
        self.addAction(self.act_fullscreen)

    def toggle_full_screen(self) -> None:
        """F11: this window fills the screen it is on (every other window stays where it is); F11 or Escape brings it back."""
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def keyPressEvent(self, ev) -> None:
        if ev.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self.showNormal()
            return
        super().keyPressEvent(ev)

    def _margins(self) -> screens.Margins:
        return margins_of(self)

    def place(self) -> dict:
        """Where this window is, as plain values for the settings file (the same keys as MainWindow.capture_place)."""
        big = self.isFullScreen() or self.isMaximized()
        geo = self.normalGeometry() if big else self.geometry()
        rect = _rect(geo)
        info = screens.screen_for_rect(screens.inflate(rect, self._margins()), self.screens_provider())
        return {"rect": rect, "screen": info.name if info else "", "screen_geometry": info.geometry if info else None, "maximized": self.isMaximized(), "dpr": info.dpr if info else 1.0}

    def ensure_on_screens(self, infos=None) -> bool:
        """Move this window back onto a screen (and cut it to the screen's usable area) when its screen went away or got smaller. True when it was changed."""
        if self.isFullScreen() or self.isMaximized():
            return False
        infos = self.screens_provider() if infos is None else infos
        m = self._margins()
        outer = screens.inflate(_rect(self.geometry()), m)
        new, info = screens.restore_rect(outer, infos)
        if info is None or new == outer:
            return False
        self.setGeometry(_qrect(screens.deflate(new, m)))
        return True

    def move_to_screen(self, info: screens.ScreenInfo) -> None:
        """Centre this window on `info`'s usable area (its size is kept when it fits)."""
        m = self._margins()
        outer = screens.inflate(_rect(self.geometry()), m)
        a = info.available
        w, h = min(outer.w, a.w), min(outer.h, a.h)
        new = screens.fit_rect(screens.Rect(a.x + (a.w - w) // 2, a.y + (a.h - h) // 2, w, h), a)
        if self.isFullScreen() or self.isMaximized():
            self.showNormal()
        self.setGeometry(_qrect(screens.deflate(new, m)))

    def apply_place(self, place: dict, infos=None) -> None:
        """Put the window where `place` (from `place()` or the settings file) says, on a screen that exists now: its own screen when that is still there, else the one that
        holds most of it, else the primary one; never half outside a screen."""
        infos = self.screens_provider() if infos is None else infos
        m = self._margins()
        outer = screens.inflate(place["rect"], m)
        new, info = screens.restore_rect(outer, infos, saved_screen=place.get("screen") or "", saved_screen_geometry=place.get("screen_geometry"))
        self.setGeometry(_qrect(screens.deflate(new, m)) if info is not None else _qrect(place["rect"]))
        if place.get("maximized"):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def closeEvent(self, ev) -> None:
        self.closed.emit(self)
        super().closeEvent(ev)


class MainWindow(QMainWindow):
    def __init__(self, rec, thememgr: ThemeManager, settings_path=None, controller: Controller | None = None, parent=None, *, tracks=None, player_kind: str = "auto",
                 marks_dir=None):
        """`tracks`: the `scale.TrackData` list the loader built (with pyramids); `player_kind`: "auto", "pyav" or "qtmm" (player_factory). Both only matter when no
        `controller` is given. `marks_dir`: the folder of the hand marks (the browser viewer's annotations folder; default: annotations.default_folder())."""
        super().__init__(parent)
        self.rec, self.thememgr = rec, thememgr
        self.ctl = controller or Controller(rec, tracks=tracks, kind=player_kind)
        self.settings = LayoutSettings(settings_path) if settings_path else None
        self.keeping = ViewerMemory(self)                        # what the person changes is there at the next start (viewer_memory.py)
        self._substituted = False                                # the compact layout took the place of one that does not fit the screen (`ensure_fits`)
        self._qt_keeps_state = False                             # Qt still holds the panels of a start for the maximised window: they must not be re-arranged
        self._fit_again = False                                  # ... and `ensure_fits` found meanwhile that they do not fit the screen
        self.docks: dict[str, QDockWidget] = {}
        self.extra_windows: list[VideoWindow] = []
        self._sized = False
        self._restored = False                                   # a layout or a window place was restored: the default sizes must not undo it
        self.screens_provider = screen_infos                     # a test hands over fake screens (a list of screens.ScreenInfo)
        self._layout_mode = "standard"                           # "standard" or "compact" (screens.layout_class): which default layout is applied
        self._layout_choice = self.settings.layout_choice() if self.settings is not None else "auto"       # "auto" (by the screen), or the layout that the View menu forces (LAYOUT_CHOICES)
        self._screen_check_pending = False
        self._window_handle_wired = False
        self._gone_screens: set = set()                          # names of screens that were just unplugged (Qt may still list them while it says so)
        self.setWindowTitle(f"GazeWake  –  {rec.label}")
        self.setWindowIcon(icons.app_icon())
        self.setObjectName("MainWindow")
        self.setDockNestingEnabled(True)
        self.setTabPosition(Qt.DockWidgetArea.AllDockWidgetAreas, QTabWidget.TabPosition.North)
        self.setCentralWidget(EmptyCentral())
        self.resize(DEFAULT_WINDOW_SIZE)
        self.keeping.apply_playback(self.ctl)                    # gaze ring and trail, speed, ticked tracks: before the panels and menus are made from them

        self.video_view = VideoView(self.ctl, thememgr, title="")
        self.video2_view = VideoView(self.ctl, thememgr, title="View 2")
        self.timeline = TimelineView(self.ctl, thememgr)
        self.signals_panel = SignalsPanel(self.ctl, thememgr)
        self.map_panel = MapPanel(self.ctl, thememgr, settings=self.settings)
        self.playback = PlaybackBar(self.ctl, thememgr)
        for key, widget in (("video", self.video_view), ("video2", self.video2_view), ("timeline", self.timeline), ("signals", self.signals_panel),
                            ("map", self.map_panel), ("playback", self.playback)):
            self._make_dock(key, widget)
        self.marks = MarkStore.for_recording(rec, marks_dir, settings=self.settings.q if self.settings is not None else None)       # the hand marks (marks.py): the browser viewer's own file
        self.marks_actions = MarksActions(self.marks, self.ctl, self)
        self.marks_panel = MarksPanel(self.marks, self.marks_actions, self.ctl, thememgr)
        self.timeline.set_marks(self.marks)
        self.timeline.markEditRequested.connect(self.edit_mark)
        self._make_dock("marks", self.marks_panel)
        self.marks_actions.install(self)
        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._build_status()
        self.apply_default_layout(compact=False)                 # the standard arrangement, whatever the screen: `fit_to_screen()` (the start path) adapts it to the screen
        self._wire_screen_events()
        self.ctl.errorOccurred.connect(lambda msg: self.statusBar().showMessage(msg, 8000))
        self.ctl.pictureUnavailable.connect(lambda i, why: self.statusBar().showMessage(f"Picture {i:,} cannot be shown. {why}", 8000))
        self.ctl.warningRaised.connect(lambda text: self.statusBar().showMessage(text, 15000))
        self.map_panel.message.connect(lambda text: self.statusBar().showMessage(text, 12000))
        self.marks.messageRaised.connect(lambda level, text: self.statusBar().showMessage(text, 15000 if level != "info" else 8000))
        for text in self.marks.notices:                           # e.g. a damaged marks file that was set aside when this window opened
            self.statusBar().showMessage(text, 20000)
        if self.ctl.warning:
            self.statusBar().showMessage(self.ctl.warning, 15000)
        self.keeping.wire()                                      # the map's and the Marks panel's remembered choices; from here on the person's choices are kept
        self.ctl.seek_frame(0)

    # ---- docks
    def _make_dock(self, key: str, widget: QWidget) -> QDockWidget:
        d = QDockWidget(DOCK_TITLES[key], self)
        d.setObjectName(f"dock_{key}")
        d.setWidget(widget)
        d.setTitleBarWidget(DockTitleBar(d))
        d.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable | QDockWidget.DockWidgetFeature.DockWidgetMovable | QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        d.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        d.dockLocationChanged.connect(lambda *_: QTimer.singleShot(0, self.fix_tab_bars))      # a panel moved: it may have joined a tab group
        d.visibilityChanged.connect(lambda shown, d=d: shown and QTimer.singleShot(0, self, functools.partial(self._rescue_floating_dock, d)))
        self.docks[key] = d
        self.keeping.watch(d)
        return d

    def apply_default_layout(self, compact: bool | None = None) -> None:
        """The arrangement at start and after 'Reset layout': signals list | scene video | map in the top row, the timeline below, the playback bar at the bottom.
        The second scene video is hidden (View menu). `compact`: True for the layout of a small screen (see `_apply_compact_layout`), False for the standard one;
        None (what 'Reset layout' passes) takes the one that the View menu's choice says; with the choice "auto" the standard layout is applied and MEASURED (`standard_fits`:
        the window's real minimum size, with the rows of the timeline), and the compact one takes its place when the standard one does not fit this screen."""
        if compact is None:
            if self._layout_choice != "auto":
                compact = self._layout_choice == "compact"
            else:
                info = self._screen_here()
                self._apply_standard_layout()                                       # measured, not guessed: the minimum size of the window is the real need of every panel
                if info is None or self.standard_fits(info.available):
                    return
                compact = True
        if compact:
            self._apply_compact_layout()
        else:
            self._apply_standard_layout()

    def standard_need(self) -> tuple:
        """(width, height) of the outer size at which the STANDARD layout, as it is applied now, gives the scene video its comfort height (screens.STANDARD_VIDEO_COMFORT_H) and
        cuts nothing: the window's minimum size (the panels' own minimum sizes, the timeline's from its rows, the playback bar's) plus what the video lacks of its comfort
        height, and at least screens.STANDARD_MIN_W wide. Only meaningful while the standard layout is the one that is applied."""
        w, h = self._min_outer()
        return max(w, screens.STANDARD_MIN_W), h + max(0, screens.STANDARD_VIDEO_COMFORT_H - self.video_view.minimumSize().height())

    def standard_fits(self, area: screens.Rect) -> bool:
        """Does the standard layout (it must be the one that is applied) fit `area` with a comfortable video and nothing cut?"""
        return screens.layout_class(area, self.standard_need()) == "standard"

    def _apply_standard_layout(self) -> None:
        """The standard arrangement (see `apply_default_layout`)."""
        for d in self.docks.values():
            d.setFloating(False)
            self.removeDockWidget(d)
        D, L, B = self.docks, Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.BottomDockWidgetArea
        self.addDockWidget(L, D["signals"])
        self.addDockWidget(L, D["video"])
        self.splitDockWidget(D["signals"], D["video"], Qt.Orientation.Horizontal)
        self.addDockWidget(L, D["map"])
        self.splitDockWidget(D["video"], D["map"], Qt.Orientation.Horizontal)
        self.addDockWidget(B, D["timeline"])
        self.addDockWidget(B, D["playback"])
        self.splitDockWidget(D["timeline"], D["playback"], Qt.Orientation.Vertical)
        for key in ("signals", "video", "map", "timeline", "playback"):
            D[key].show()
        if "marks" in D:                                                            # the hand marks: a tab beside the signals list
            self.tabifyDockWidget(D["signals"], D["marks"])
            D["marks"].show()
            D["signals"].raise_()
        self.tabifyDockWidget(D["video"], D["video2"])                              # in the layout (so that a saved layout holds it), but hidden
        D["video2"].hide()
        D["video"].raise_()
        self._restored = False
        self._set_layout_mode("standard")
        self._apply_default_sizes()
        self._activate_layout()

    def _activate_layout(self) -> None:
        """Make the window's own minimum size follow the layout that was just applied. Qt does that on its next trip through the event loop; a window that is cut to the
        screen before that is still held to the minimum of the layout it had before (a compact window that came out of the standard one stayed 521 pixels high, 100 more
        than its panels need)."""
        lay = self.layout()
        if lay is not None:
            lay.invalidate()
            lay.activate()

    def _set_layout_mode(self, mode: str) -> None:
        """What goes with a default layout besides the places of the panels: the tool bar (the compact layout has none: its menus say the same), the height of the panels'
        title bars and the smallest scene video."""
        self._layout_mode = mode
        compact = mode == "compact"
        tb = getattr(self, "toolbar", None)
        if tb is not None:
            tb.setVisible(not compact)
        for d in self.docks.values():
            bar = d.titleBarWidget()
            if hasattr(bar, "set_compact"):
                bar.set_compact(compact)
        for v in (self.video_view, self.video2_view):
            v.setMinimumSize(COMPACT_VIDEO_MIN if compact else STANDARD_VIDEO_MIN)
        self.timeline.min_track_h = COMPACT_MIN_TRACK_H if compact else STANDARD_MIN_TRACK_H     # thin tracks keep every lane and the marks in view on a short timeline
        self.timeline.invalidate_layer()
        self.timeline.update()

    def _apply_compact_layout(self) -> None:
        """The arrangement for a screen that is too small for the standard one (screens.layout_class): the scene video and the timeline SIDE BY SIDE in one row, the
        playback bar under them over the whole width, no tool bar, slimmer panel title bars; so the three that matter need about 250 logical pixels of height less than in
        the standard layout. Every other panel (the signals list, the map, and any that is added later) is tabbed into one group at the left of the video when the screen
        is wide and high enough (screens.COMPACT_SIDE_MIN_W and COMPACT_SIDE_MIN_H), else hidden; the View menu shows them."""
        D, L, B = self.docks, Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.BottomDockWidgetArea
        core = ("video", "video2", "timeline", "playback")
        side = [d for key, d in D.items() if key not in core]
        info = self._screen_here()
        self._compact_side = bool(side) and info is not None and info.available.w >= screens.COMPACT_SIDE_MIN_W and info.available.h >= screens.COMPACT_SIDE_MIN_H
        for d in D.values():
            d.setFloating(False)
            self.removeDockWidget(d)
        if side:
            self.addDockWidget(L, side[0])
        self.addDockWidget(L, D["video"])
        if side:
            self.splitDockWidget(side[0], D["video"], Qt.Orientation.Horizontal)
            for d in side[1:]:
                self.tabifyDockWidget(side[0], d)
        self.addDockWidget(L, D["timeline"])
        self.splitDockWidget(D["video"], D["timeline"], Qt.Orientation.Horizontal)
        self.addDockWidget(B, D["playback"])
        for d in (D["video"], D["timeline"], D["playback"]):
            d.show()
        for d in side:
            d.setVisible(self._compact_side)
        if side:
            side[0].raise_()
        self.tabifyDockWidget(D["video"], D["video2"])
        D["video2"].hide()
        D["video"].raise_()
        self._restored = False
        self._set_layout_mode("compact")
        self._apply_default_sizes()
        self._activate_layout()

    def _apply_default_sizes(self) -> None:
        D = self.docks
        w, h = self.width(), self.height()
        if self._layout_mode == "compact":
            side = [d for key, d in D.items() if key not in ("video", "video2", "timeline", "playback")] if getattr(self, "_compact_side", False) else []
            side_w = SIDE_PANEL_W if side else 0
            row_w = max(2 * 200, w - side_w - 12)
            video_w = int(row_w * 0.42)
            self.resizeDocks(side[:1] + [D["video"], D["timeline"]], ([side_w] if side else []) + [video_w, row_w - video_w], Qt.Orientation.Horizontal)
            chrome = self.menuBar().sizeHint().height() + self.statusBar().sizeHint().height() + (self.toolbar.sizeHint().height() if self.toolbar.isVisible() else 0)
            play_h = DockTitleBar.COMPACT_H + 56 + 8
            self.resizeDocks([D["video"], D["playback"]], [max(120, h - chrome - play_h - 10), play_h], Qt.Orientation.Vertical)
            return
        side = 270
        self.resizeDocks([D["signals"], D["video"], D["map"]], [side, max(400, w - 2 * side - 40), side + 40], Qt.Orientation.Horizontal)
        timeline_h = max(TIMELINE_DEFAULT_H, D["timeline"].minimumSizeHint().height())          # (the dock's own minimum follows the rows of the timeline: a row added there is counted)
        play_h = max(PLAYBACK_DEFAULT_H, D["playback"].minimumSizeHint().height())
        video_h = max(STANDARD_VIDEO_MIN.height(), h - timeline_h - play_h - CHROME_ALLOWANCE)  # the video gives way before the timeline does (the timeline's rows are never cut)
        self.resizeDocks([D["video"], D["timeline"], D["playback"]], [video_h, timeline_h, play_h], Qt.Orientation.Vertical)

    def fix_tab_bars(self) -> None:
        """The tab bars of tabbed panels are made by Qt on demand; with a style sheet's padding they cut short names ("Sign..."), so they get no eliding."""
        for bar in self.findChildren(QTabBar):
            if bar.elideMode() != Qt.TextElideMode.ElideNone:
                bar.setElideMode(Qt.TextElideMode.ElideNone)

    def event(self, ev) -> bool:
        done = super().event(ev)
        if ev.type() in (QEvent.Type.LayoutRequest, QEvent.Type.ChildAdded):
            self.fix_tab_bars()
        elif ev.type() in (QEvent.Type.DevicePixelRatioChange, QEvent.Type.ScreenChangeInternal):
            self._schedule_screen_check()                      # the window moved to a screen with another scale: it keeps its logical size and stays inside the new screen
        keeping = getattr(self, "keeping", None)               # (events come during construction too)
        if keeping is not None:
            keeping.window_event(ev)
        return done

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        handle = self.windowHandle()
        if handle is not None and not self._window_handle_wired:
            self._window_handle_wired = True
            handle.screenChanged.connect(self._schedule_screen_check)
        if not self._sized:
            self._sized = True
            QTimer.singleShot(0, self._default_sizes_unless_restored)
        if self._qt_keeps_state:
            QTimer.singleShot(STATE_KEPT_MS, self, self._state_dropped)
        self.keeping.shown()                                   # (after that: only from then on is a change of the arrangement written)

    def _default_sizes_unless_restored(self) -> None:
        if not self._restored:
            self._apply_default_sizes()

    def _state_dropped(self) -> None:
        """Qt holds nothing of the start any more: the panels may be re-arranged again, and what had to wait for that is done now."""
        self._qt_keeps_state = False
        if self._fit_again:
            self._fit_again = False
            self._schedule_screen_check()

    def show_second_video_dock(self) -> QDockWidget:
        """The second scene video as a floating panel next to the main window (it is fed by the same controller)."""
        d = self.docks["video2"]
        d.setFloating(True)
        rect, _info = screens.floating_dock_rect((520, 420), self._outer_rect(), self._screens())
        d.setGeometry(_qrect(rect))                                 # (a floating panel draws its own frame: the rectangle is its geometry)
        d.show()
        d.raise_()
        return d

    def new_video_window(self, screen: screens.ScreenInfo | None = None) -> VideoWindow:
        """Another scene video in its own top-level window: on the other screen when there are two or more (centred there), else near the main window; always inside
        a screen. `screen`: put it on that screen (the 'Move to screen' menu)."""
        n = len(self.extra_windows) + 2
        w = VideoWindow(self.ctl, self.thememgr, f"Scene video {n}")
        w.screens_provider = self._screens
        w.view.title = f"Window {n}"
        w.closed.connect(self._video_window_closed)
        index = len(self.extra_windows)
        self.extra_windows.append(w)
        self.keeping.watch(w)
        m = margins_of(w)
        size = (w.width() + m.width, w.height() + m.height)
        if screen is not None:
            a = screen.available
            sz = (min(size[0], a.w), min(size[1], a.h))
            rect = screens.fit_rect(screens.Rect(a.x + (a.w - sz[0]) // 2, a.y + (a.h - sz[1]) // 2, sz[0], sz[1]), a)
        else:
            rect, _info = screens.new_window_rect(size, self._outer_rect(), self._screens(), index)
        w.setGeometry(_qrect(screens.deflate(rect, m)))
        w.show()
        return w

    def _video_window_closed(self, window) -> None:
        if window in self.extra_windows:
            self.extra_windows.remove(window)
            self.keeping.touch()

    def video_views(self) -> list[VideoView]:
        """Every scene video view that exists: in its dock, in the second dock and in separate windows."""
        return [self.video_view, self.video2_view] + [w.view for w in self.extra_windows]

    # ---- the map: a GPS route file
    def open_gpx_dialog(self) -> bool:
        """File > Open GPS route (GPX): shows the map panel (it may have been closed), asks for the file and reads it on a worker thread."""
        self.docks["map"].show()
        return self.map_panel.choose_and_load()

    def open_gpx(self, path) -> bool:
        """Read this GPS route file and show it on the map (`--gpx FILE`, and the study window). False when a file is being read already."""
        with self.keeping.program_change():                      # a map that the person had hidden is shown for this route, and stays hidden for the next start
            self.docks["map"].show()
        return self.map_panel.load_gpx(path)

    # ---- layout save, restore, reset
    def layout_snapshot(self) -> dict:
        """What the arrangement is, in plain values (for comparing before and after a restore): per panel floating, visible, dock area and tab group."""
        snap = {}
        for key, d in self.docks.items():
            snap[key] = {"floating": d.isFloating(), "visible": d.isVisible() or d.isFloating() and not d.isHidden(), "area": int(self.dockWidgetArea(d).value),
                         "tabbed_with": sorted(x.objectName() for x in self.tabifiedDockWidgets(d))}
        return snap

    def capture_place(self) -> dict:
        """Where this window is, as plain values for the settings file: the rectangle of its client area (the NORMAL one while it is maximised or full screen), the screen it
        is on (name and geometry, so that a restore on a changed set of screens can tell), whether it is maximised, and the screen's scale."""
        big = self.isFullScreen() or self.isMaximized()
        rect = _rect(self.normalGeometry() if big else self.geometry())
        info = self._screen_here()
        return {"rect": rect, "screen": info.name if info else "", "screen_geometry": info.geometry if info else None, "maximized": self.isMaximized(), "dpr": info.dpr if info else 1.0}

    def save_layout(self) -> QByteArray:
        state = self.saveState(STATE_VERSION)
        if self.settings is not None:
            self.settings.save_layout(state, self.saveGeometry(), self.capture_place(), [w.place() for w in self.extra_windows], self._layout_mode)
        self.statusBar().showMessage("Layout saved.", 4000)
        return state

    def restore_layout(self) -> bool:
        """Put the panels, the window and the extra video windows back as 'Save layout' left them. It never raises: a layout from an older version of the program, with
        other panels than this one has, restores what Qt can match by name; one that Qt cannot restore at all (False) leaves the default layout of this screen. Whatever is
        restored is then made to fit the screens that exist now (`ensure_fits`, `_clamp_floating_docks`): a window that is bigger than the screen is cut, one on a screen
        that is gone is moved to the primary one, a saved layout that needs more room than this screen has is replaced by the compact layout."""
        if self.settings is None:
            return False
        loaded = self.settings.load_layout()
        if loaded is None:
            self.statusBar().showMessage("There is no saved layout yet.", 4000)
            return False
        state, geometry = loaded
        self._restored = True                                     # before anything is applied: the default sizes that a first show() schedules must not follow
        self._substituted = False
        placed = False
        place = None
        try:
            place = self.settings.load_place("layout")
            if place is not None:
                self.apply_place(place)
                placed = True
            elif geometry is not None and not geometry.isEmpty() and geometry != self.saveGeometry():          # a window that is already as saved is left alone
                self.restoreGeometry(geometry)
                placed = True
            self._set_layout_mode(self.settings.layout_mode())
            ok = self._restore_state(state, self.settings.layout_version())
            if ok:
                self.fix_tab_bars()
                self._clamp_floating_docks()
                self._restore_windows(self.settings.load_windows())
        except Exception:                                         # noqa: BLE001 - a settings file from anywhere must never end the program
            ok = False
        if not ok:
            self.apply_default_layout()
            self._restored = placed
        self.statusBar().showMessage("Layout restored." if ok else "The saved layout could not be restored.", 4000)
        self.ensure_fits()
        if ok:
            self._keep_panel_sizes(state, self.settings.layout_version())
            self.keeping.layout_restored(self._substituted or self._cut_smaller_than(place))
        return bool(ok)

    # A MAXIMISED OR FULL SCREEN WINDOW THAT IS STILL HIDDEN: what restoreState is given then, Qt (6.12) keeps, to size the panels once more when the window has its
    # full size, and re-arranging the panels meanwhile ends the whole program (an access violation). So a start gives the panels without that flag, lets `ensure_fits`
    # replace them if they do not fit the screen, and only panels that stay are given once more with the flag.
    def _full_when_shown(self):
        """The maximised and full screen flags of a window that is not shown yet (none for a window that is shown)."""
        if self.isVisible():
            return Qt.WindowState.WindowNoState
        return self.windowState() & (Qt.WindowState.WindowMaximized | Qt.WindowState.WindowFullScreen)

    def _restore_state(self, state: QByteArray, version: int) -> bool:
        """`restoreState` such that the panels may still be re-arranged afterwards (see above)."""
        full = self._full_when_shown()
        if not full:
            return bool(self.restoreState(state, version))
        self.setWindowState(self.windowState() & ~full)
        try:
            return bool(self.restoreState(state, version))
        finally:
            self.setWindowState(self.windowState() | full)

    def _keep_panel_sizes(self, state: QByteArray, version: int) -> None:
        """The last step of putting panels back: when the window is about to be shown maximised and these panels stay, Qt gets them again, so that they have the sizes
        of the full window and not those of the smaller one behind it."""
        if self._full_when_shown() and not self._substituted:
            self.restoreState(state, version)
            self._qt_keeps_state = True
            self.fix_tab_bars()
            self._clamp_floating_docks()

    def _cut_smaller_than(self, place: dict | None) -> bool:
        """Was the window made smaller than `place` (the saved rectangle) says, to fit the screen?"""
        if place is None:
            return False
        now, was = self.capture_place()["rect"], place["rect"]
        return now.w < was.w or now.h < was.h

    def _restore_last(self, record: dict) -> bool:
        """The arrangement used the last time (`LayoutSettings.load_last`): the window where it was, the panels as they were (or, when the default was used, the
        default of this screen), the extra video windows; all fitted to the screens that exist now, like a saved layout. False when it cannot be restored: the caller
        goes on with the saved layout."""
        place, saved = record["place"], record["kind"] == "saved"
        self._restored, self._substituted = True, False           # (`_restored` before anything: the default sizes that a first show() schedules must not follow)
        try:
            self.apply_place(place)
            if saved:
                self._set_layout_mode(record["mode"])
                if not self._restore_state(QByteArray(record["state"]), record["state_version"]):
                    raise ValueError("the state of the panels cannot be read")
                self.fix_tab_bars()
                self._clamp_floating_docks()
                self._activate_layout()                           # (the window's minimum size must be that of these panels before it is fitted to the screen)
            else:
                self.apply_default_layout()                       # (which sizes the panels again when the window is shown)
            self._restore_windows(record["windows"])
        except Exception:                                         # noqa: BLE001 - a settings file from anywhere must never end the program
            self.apply_default_layout()
            return False
        self.ensure_fits()
        info = self._screen_here()
        if saved and self._layout_mode == "compact" and self._layout_choice != "standard" and info is not None and not self.layout_fits(info.available):
            self.apply_default_layout(compact=True)               # a compact arrangement of a larger screen: the compact layout of this one
            self._substituted = True
            self.ensure_fits()
        if saved:
            self._keep_panel_sizes(QByteArray(record["state"]), record["state_version"])
        self.keeping.is_default = not saved
        self.keeping.differs = saved and (self._substituted or self._cut_smaller_than(place))
        return True

    # ---- screens: where the window goes, and what happens when the screens change
    def _screens(self) -> list:
        try:
            return [s for s in self.screens_provider() if s.name not in self._gone_screens]
        except Exception:                                         # noqa: BLE001 - a screen list that cannot be read is no screen list
            return []

    def _outer_rect(self) -> screens.Rect:
        """The window's rectangle with its frame (title bar and borders), in logical pixels."""
        return screens.inflate(_rect(self.geometry()), margins_of(self))

    def _screen_here(self) -> screens.ScreenInfo | None:
        return screens.screen_for_rect(self._outer_rect(), self._screens())

    def _min_outer(self) -> tuple:
        """The smallest outer size that the window's layout allows (Qt grows a window that is smaller than this)."""
        mh, m = self.minimumSizeHint(), margins_of(self)
        return (mh.width() + m.width, mh.height() + m.height)

    def layout_fits(self, area: screens.Rect | None = None) -> bool:
        """Can the window, with its present layout, be as small as the available area of its screen? (The panels' minimum sizes decide; see `_min_outer`.)"""
        if area is None:
            info = self._screen_here()
            if info is None:
                return True
            area = info.available
        w, h = self._min_outer()
        return w <= area.w and h <= area.h

    def ensure_fits(self) -> bool:
        """Make sure the window is on a screen that exists, inside its usable area, and that its layout can be that small: a window bigger than the area is cut, one that
        hangs out or sits on a screen that is gone is moved (screens.restore_rect); when the panels' minimum sizes do not fit the area the compact layout replaces the
        standard one (the status bar says so). A full screen window is left to the system, and so is the place and size of a maximised one (its panels still have to fit).
        Returns True when something was changed."""
        if self.isFullScreen():
            return False
        infos = self._screens()
        if not screens.usable_screens(infos):
            return False
        changed = False
        outer = self._outer_rect()
        info = screens.screen_for_rect(outer, infos)
        if self._layout_mode != "compact" and self._layout_choice != "standard" and not self.layout_fits(info.available):          # (the person who chose "Standard layout" keeps it)
            if self._qt_keeps_state:                                  # re-arranging now would end the program (see `_restore_state`): done in a moment
                self._fit_again = True
            else:
                self.apply_default_layout(compact=True)
                self.statusBar().showMessage("This screen is too small for the saved layout: the compact layout is shown. 'Reset layout' re-arranges the panels for this screen.", 15000)
                self._substituted = True
                changed = True
        if self.isMaximized():
            return changed
        new, _info = screens.restore_rect(outer, infos, min_size=self._min_outer())
        if new != outer:
            self.setGeometry(_qrect(screens.deflate(new, margins_of(self))))
            changed = True
        return changed

    def fit_to_screen(self) -> bool:
        """What the start path does with a window whose layout and size are still the defaults: the default layout that fits this screen (`_choose_default_layout`: the one
        that the View menu's choice forces, else the standard layout when its real minimum size, with the rows of the timeline, leaves the video a comfortable size on this
        screen, else the compact one), the window cut to the usable area of the screen (the task bar taken off, the frame reserved: 16 x 40 pixels at least), and a window that
        was never shown centred on the area. At 150 % scaling a 1366 x 768 laptop screen is 911 x 512 logical pixels, a 1280 x 720 one 853 x 480: the default size of 1480 x 940
        does not fit those, and neither do the standard layout's minimum sizes (about 880 pixels of height), hence the compact layout. Safe to call twice. Returns True when
        the geometry changed."""
        info = self._screen_here()
        if info is None:
            return False
        before = self.geometry()
        if not self._restored:
            self._choose_default_layout(info.available)
        self.ensure_fits()
        if not self._restored and not self.isVisible():
            outer = self._outer_rect()
            a = info.available
            centred = screens.fit_rect(screens.Rect(a.x + (a.w - outer.w) // 2, a.y + (a.h - outer.h) // 2, outer.w, outer.h), a)
            if centred != outer:
                self.setGeometry(_qrect(screens.deflate(centred, margins_of(self))))
        return self.geometry() != before

    def _choose_default_layout(self, area: screens.Rect) -> None:
        """Make the layout that this screen's `area` gets by default the one that is applied: the one the View menu's choice forces, else (choice "auto") the standard layout
        when it fits `area` comfortably (`standard_fits`: measured with the standard layout applied), else the compact one. Nothing is re-arranged when it is applied already."""
        if self._layout_choice != "auto":
            if (self._layout_choice == "compact") != (self._layout_mode == "compact"):
                self.apply_default_layout(compact=self._layout_choice == "compact")
            return
        if self._layout_mode != "standard":
            self._apply_standard_layout()                                          # (to measure it)
        if not self.standard_fits(area):
            self._apply_compact_layout()

    def set_layout_choice(self, choice: str) -> None:
        """The View menu's "Automatic layout" / "Standard layout" / "Compact layout": which default layout this window uses on whatever screen it is on (`auto`: by the
        screen). It is remembered in the settings file, the panels are re-arranged at once as 'Reset layout' does, and the window is made to fit the screen again."""
        if choice not in LAYOUT_CHOICES:
            raise ValueError(f"unknown layout choice {choice!r}; use one of {LAYOUT_CHOICES}")
        self._layout_choice = choice
        if self.settings is not None:
            self.settings.set_layout_choice(choice)
        act = getattr(self, "layout_choice_actions", {}).get(choice)
        if act is not None and not act.isChecked():
            act.blockSignals(True)                                                 # (the menu shows the choice without asking for it again)
            act.setChecked(True)
            act.blockSignals(False)
        self.apply_default_layout()
        self.ensure_fits()
        self.keeping.keep_default()
        self.statusBar().showMessage({"auto": "Layout chosen by the screen.", "standard": "Standard layout.", "compact": "Compact layout."}[choice], 4000)

    def restore_window(self) -> bool:
        """Put the window at the place, size and screen it had when it was closed the last time (False when nothing is saved). A place that no longer fits the screens is
        cut and moved (ensure_fits), never ignored."""
        if self.settings is None:
            return False
        place = self.settings.load_place("window")
        geometry = self.settings.load_window()
        if place is None and geometry is None:
            return False
        self._restored = True
        ok = True
        try:
            if place is not None:
                self.apply_place(place)
            else:
                ok = bool(self.restoreGeometry(geometry))
        except Exception:                                         # noqa: BLE001
            ok = False
        self.ensure_fits()
        return ok

    def apply_place(self, place: dict) -> None:
        """Put the window where `place` says (see VideoWindow.apply_place) on a screen that exists now; a maximised place maximises it."""
        m = margins_of(self)
        outer = screens.inflate(place["rect"], m)
        new, info = screens.restore_rect(outer, self._screens(), saved_screen=place.get("screen") or "", saved_screen_geometry=place.get("screen_geometry"))
        self.setGeometry(_qrect(screens.deflate(new, m)) if info is not None else _qrect(place["rect"]))
        if place.get("maximized"):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def restore_startup(self) -> str:
        """What a start does, in this order of precedence: (1) the arrangement used the last time (viewer_memory.py); (2) when there is none (or it cannot be
        restored), the saved layout, with the place it was saved at; (3) else the place the window had when it was closed the last time; (4) else the default for this
        screen (`fit_to_screen`: default layout, default size, centred). Whichever it was, the result is fitted to the screens that exist NOW (a saved size that no
        longer fits is clamped, not ignored). Nothing of it is written back: only what changes afterwards is. Never raises. Returns "last", "layout", "window" or ""."""
        what = ""
        try:
            last = self.settings.load_last() if self.settings is not None else None
            if last is not None and self._restore_last(last):
                what = "last"
            elif self.settings is not None and self.settings.load_layout() is not None and self.restore_layout():
                what = "layout"
            elif self.restore_window():
                what = "window"
        except Exception:                                         # noqa: BLE001
            what = ""
        if not what:
            self.fit_to_screen()
        if self.settings is not None and self.settings.newer_last():
            self.keeping.differs = True                           # a newer program's arrangement stays until the person changes the panels here
        return what

    def _clamp_floating_docks(self) -> int:
        """Floating panels that came back from a saved layout outside every screen (the screen they were on is gone) are moved inside one. Returns how many were moved."""
        infos = self._screens()
        moved = 0
        for d in self.docks.values():
            if not (d.isFloating() and not d.isHidden()):
                continue
            outer = _rect(d.frameGeometry())
            new, info = screens.restore_rect(outer, infos)
            if info is not None and new != outer:
                m = margins_of(d, fallback=False)
                d.setGeometry(_qrect(screens.deflate(new, m)))
                moved += 1
        return moved

    def _rescue_floating_dock(self, d: QDockWidget) -> None:
        """A floating panel that is shown where its title bar cannot be reached (it was last on a screen that is gone) comes onto a screen."""
        try:
            if not (d.isFloating() and d.isVisible()):
                return
            infos, outer = self._screens(), _rect(d.frameGeometry())
            if not screens.usable_screens(infos) or screens.title_bar_usable(outer, infos, title_h=DockTitleBar.COMPACT_H):
                return
            new, info = screens.restore_rect(outer, infos)
            if info is not None and new != outer:
                d.setGeometry(_qrect(screens.deflate(new, margins_of(d, fallback=False))))
        except RuntimeError:                                      # the panel is gone
            pass

    def _restore_windows(self, places: list) -> None:
        """The extra video windows of a saved layout: the ones that exist are put at the saved places in order, the missing ones are made."""
        for i, place in enumerate(places):
            w = self.extra_windows[i] if i < len(self.extra_windows) else self.new_video_window()
            w.apply_place(place, self._screens())

    def ensure_on_screens(self) -> int:
        """Everything that is shown goes back onto a screen that exists: the main window (and its layout), the floating panels, the extra video windows. Called when a
        screen is removed or changes its size or scale. Returns how many windows were moved."""
        moved = 1 if self.ensure_fits() else 0
        moved += self._clamp_floating_docks()
        infos = self._screens()
        moved += sum(1 for w in self.extra_windows if w.ensure_on_screens(infos))
        return moved

    def _wire_screen_events(self) -> None:
        """Screens that come and go, the primary screen that changes, a screen whose size or scale changes: the windows follow (a short delay merges many events into one
        check). The signals of the application are connected to methods of this window, so they are gone with it."""
        app = QGuiApplication.instance()
        if app is None:
            return
        app.screenAdded.connect(self._screen_added)
        app.screenRemoved.connect(self._screen_removed)
        app.primaryScreenChanged.connect(self._primary_changed)
        for s in QGuiApplication.screens():
            self._watch_screen(s)

    def _watch_screen(self, s) -> None:
        s.geometryChanged.connect(self._schedule_screen_check)
        s.availableGeometryChanged.connect(self._schedule_screen_check)
        s.logicalDotsPerInchChanged.connect(self._schedule_screen_check)

    def _screen_added(self, s) -> None:
        self._watch_screen(s)
        self._schedule_screen_check()

    def _primary_changed(self, *_args) -> None:
        self._schedule_screen_check()

    def _screen_removed(self, s) -> None:
        """A screen was unplugged: whatever is on it moves to the primary one AT ONCE (with the screen list as it is without that screen, in case Qt still lists it)."""
        if self.isVisible():
            self._gone_screens.add(s.name())
            try:
                self.ensure_on_screens()
            finally:
                self._gone_screens.discard(s.name())
        self._schedule_screen_check()

    def _schedule_screen_check(self, *_args) -> None:
        if not getattr(self, "_screen_check_pending", True):         # (an event during construction, before the flag exists, is ignored)
            self._screen_check_pending = True
            QTimer.singleShot(0, self._screen_check)

    def _screen_check(self) -> None:
        self._screen_check_pending = False
        self._refresh_screen_menu()
        if self.isVisible():
            self._substituted = False
            self.ensure_on_screens()
            if self._substituted:
                self.keeping.substituted()
            self.keeping.screens_changed()

    def toggle_full_screen(self) -> None:
        """F11: the window fills the screen it is on; F11 again brings it back to the size and place it had."""
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _video_window_to_move(self):
        if self.extra_windows:
            return self.extra_windows[-1]
        d = self.docks["video2"]
        return d if d.isFloating() and not d.isHidden() else None

    def move_video_window_to_screen(self, index: int):
        """'Move to screen' (View menu, listed only when there is more than one screen): the newest extra video window, else the floating second video panel, moves to
        screen number `index` of the list (centred on its usable area); with none of them a new video window is opened there. Returns the window or panel."""
        infos = screens.usable_screens(self._screens())
        if not 0 <= index < len(infos):
            return None
        info = infos[index]
        target = self._video_window_to_move()
        if target is None:
            return self.new_video_window(screen=info)
        if isinstance(target, VideoWindow):
            target.move_to_screen(info)
        else:
            a = info.available
            w, h = min(target.width(), a.w), min(target.height(), a.h)
            target.setGeometry(_qrect(screens.fit_rect(screens.Rect(a.x + (a.w - w) // 2, a.y + (a.h - h) // 2, w, h), a)))
        return target

    def _refresh_screen_menu(self) -> None:
        menu = getattr(self, "menu_screens", None)
        if menu is None:
            return
        infos = screens.usable_screens(self._screens())
        menu.menuAction().setVisible(len(infos) > 1)
        menu.clear()
        for i, info in enumerate(infos):
            a = menu.addAction(screens.describe_screen(info, i, len(infos)))
            a.triggered.connect(lambda _c=False, i=i: self.move_video_window_to_screen(i))

    def reset_layout(self) -> None:
        """The default arrangement for the screen the window is on (the compact one on a small screen), and the window made to fit that screen."""
        self.apply_default_layout()
        self.ensure_fits()
        self.keeping.keep_default()
        self.statusBar().showMessage("Layout reset.", 4000)

    # ---- actions
    def _action(self, text: str, slot, shortcut=None, icon: str | None = None, checkable: bool = False, checked: bool = False, tip: str = "") -> QAction:
        a = QAction(text, self)
        if icon:
            a.setIcon(icons.icon(icon))
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
            a.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        a.setCheckable(checkable)
        if checkable:
            a.setChecked(checked)
            a.toggled.connect(slot)
        else:
            a.triggered.connect(lambda _c=False: slot())
        if tip:
            a.setToolTip(tip)
            a.setStatusTip(tip)
        self.addAction(a)
        return a

    def _build_actions(self) -> None:
        c = self.ctl
        self.act_play = self._action("Play / Pause", c.toggle_play, "Space", icon="play")
        self.act_back = self._action("Frame back", lambda: c.step(-1), "Left", icon="step_back")
        self.act_fwd = self._action("Frame forward", lambda: c.step(1), "Right", icon="step_forward")
        self.act_back_s = self._action("One second back", lambda: c.jump_ms(-1000.0), "Shift+Left")
        self.act_fwd_s = self._action("One second forward", lambda: c.jump_ms(1000.0), "Shift+Right")
        self.act_whole = self._action("Show the whole recording", self.timeline.reset_view, "Home")
        self.act_gaze = self._action("Gaze ring", lambda on: c.set_overlay(gaze=on), checkable=True, checked=c.show_gaze)
        self.act_trail = self._action("Gaze trail", lambda on: c.set_overlay(trail=on), checkable=True, checked=c.show_trail)
        self.speed_group = QActionGroup(self)
        self.speed_actions = {}
        for sp in SPEEDS:
            a = self._action(f"{sp:g}×", lambda on, sp=sp: on and c.set_speed(sp), checkable=True, checked=sp == c.speed)
            self.speed_group.addAction(a)
            self.speed_actions[sp] = a
        c.speedChanged.connect(lambda sp: self.speed_actions[sp].setChecked(True) if sp in self.speed_actions else None)
        self.act_video2 = self._action("Second scene video (floating panel)", self.show_second_video_dock, icon="undock", tip="Another view of the same video, in a floating panel")
        self.act_window = self._action("New video window", self.new_video_window, "Ctrl+N", icon="undock", tip="Another view of the same video, in its own window")
        self.act_fullscreen = self._action("Full screen", self.toggle_full_screen, "F11", tip="The window fills the screen it is on (F11 again, or Escape in a video window, brings it back)")
        self.act_fullscreen.setShortcutContext(Qt.ShortcutContext.WindowShortcut)         # not application wide: a video window has its own F11
        self.act_save =self._action("Save layout", self.save_layout, "Ctrl+Shift+S", tip="Remember where the panels are")
        self.act_restore = self._action("Restore layout", self.restore_layout, tip="Go back to the saved layout")
        self.act_reset = self._action("Reset layout", self.reset_layout, tip="The arrangement the program starts with")
        self.act_open_gpx = self._action("Open GPS route (GPX)...", self.open_gpx_dialog, tip="Show the phone's GPS route of this walk on the map (the file is read here, nothing is sent anywhere)")
        self.act_quit = self._action("Quit", self.close, "Ctrl+Q")
        self.theme_group = QActionGroup(self)
        self.theme_actions = {}
        for choice, text in (("light", "Light"), ("dark", "Dark"), ("system", "Follow the system")):
            a = self._action(text, lambda on, ch=choice: on and self.set_theme(ch), checkable=True, checked=self.thememgr.choice == choice)
            self.theme_group.addAction(a)
            self.theme_actions[choice] = a
        self.layout_choice_group = QActionGroup(self)                                      # which default layout this window uses on any screen (remembered; View menu)
        self.layout_choice_actions = {}
        for choice, text, tip in (("auto", "Automatic layout", "The layout that fits the screen the window is on (the compact one on a small screen)"),
                                  ("standard", "Standard layout", "The panels in a row over the timeline, on any screen (it may not fit a small one)"),
                                  ("compact", "Compact layout", "The video and the timeline side by side, on any screen")):
            a = self._action(text, lambda on, ch=choice: on and self.set_layout_choice(ch), checkable=True, checked=self._layout_choice == choice, tip=tip)
            self.layout_choice_group.addAction(a)
            self.layout_choice_actions[choice] = a

    def set_theme(self, choice: str) -> None:
        self.thememgr.set_choice(choice)
        self.theme_actions[choice].setChecked(True)
        if self.settings is not None:
            self.settings.set_theme_choice(choice)

    def _build_menus(self) -> None:
        mb = self.menuBar()
        m = mb.addMenu("&File")
        m.addAction(self.act_open_gpx)
        m.addSeparator()
        m.addAction(self.act_quit)
        self.menu_view = mb.addMenu("&View")
        for key in ("video", "video2", "timeline", "signals", "marks", "map", "playback"):
            self.menu_view.addAction(self.docks[key].toggleViewAction())
        self.menu_view.addAction(self.act_video2)
        self.menu_view.addAction(self.act_window)
        self.menu_screens = self.menu_view.addMenu("Move video window to screen")           # listed only while there is more than one screen (_refresh_screen_menu)
        self._refresh_screen_menu()
        self.menu_view.addAction(self.act_fullscreen)
        self.menu_view.addSeparator()
        self.menu_view.addAction(self.act_gaze)
        self.menu_view.addAction(self.act_trail)
        self.menu_view.addAction(self.act_whole)
        self.menu_view.addSeparator()
        for a in self.layout_choice_actions.values():
            self.menu_view.addAction(a)
        m = mb.addMenu("&Playback")
        for a in (self.act_play, self.act_back, self.act_fwd, self.act_back_s, self.act_fwd_s):
            m.addAction(a)
        m.addSeparator()
        sp = m.addMenu("Speed")
        for a in self.speed_actions.values():
            sp.addAction(a)
        self.menu_marks = mb.addMenu("&Marks")                                     # the hand marks (marks_panel.MarksActions): the keys A, Shift + A, 1 to 9, Delete, Ctrl + Z / Y
        ma = self.marks_actions
        for a in (ma.add_point, ma.add_span, ma.go_to, ma.delete):
            self.menu_marks.addAction(a)
        self.menu_marks.addSeparator()
        for a in (ma.undo, ma.redo):
            self.menu_marks.addAction(a)
        self.menu_marks.addSeparator()
        menu_labels = self.menu_marks.addMenu("Label the selected mark")
        for a in ma.labels:
            menu_labels.addAction(a)
        self.menu_marks.addAction(ma.edit_labels)
        self.menu_marks.addSeparator()
        self.menu_marks.addAction(ma.export_csv)
        self.menu_layout = mb.addMenu("&Layout")
        for a in (self.act_save, self.act_restore, self.act_reset):
            self.menu_layout.addAction(a)
        self.menu_theme = mb.addMenu("&Theme")
        for a in self.theme_actions.values():
            self.menu_theme.addAction(a)

    def _menu_button(self, text: str, icon: str, menu: QMenu) -> QToolButton:
        b = QToolButton()
        b.setText(text)
        b.setIcon(icons.icon(icon))
        b.setIconSize(QSize(16, 16))
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        b.setMenu(menu)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setProperty("flat", True)
        return b

    def _build_toolbar(self) -> None:
        tb = QToolBar("Main", self)
        tb.setObjectName("MainToolBar")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setIconSize(QSize(16, 16))
        logo = QLabel()
        logo.setPixmap(icons.logo_pixmap(28))
        logo.setContentsMargins(4, 0, 6, 0)
        tb.addWidget(logo)
        title = QLabel("GazeWake")
        title.setProperty("role", "title")
        tb.addWidget(title)
        sep = QLabel(" " + self.rec.label)
        sep.setProperty("role", "dim")
        tb.addWidget(sep)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)
        b = QToolButton()
        b.setDefaultAction(self.act_window)
        b.setText("Video window")
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setProperty("flat", True)
        tb.addWidget(b)
        lm, tm = QMenu(self), QMenu(self)
        for a in (self.act_save, self.act_restore, self.act_reset):
            lm.addAction(a)
        for a in self.theme_actions.values():
            tm.addAction(a)
        tb.addWidget(self._menu_button("Layout", "layout", lm))
        tb.addWidget(self._menu_button("Theme", "theme", tm))
        self.toolbar = tb
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)
        tb.setWindowTitle("Toolbar")
        self.menu_view.addAction(tb.toggleViewAction())                                    # the compact layout starts without it: the menus say the same

    def _build_status(self) -> None:
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        r = self.rec
        info = QLabel(f"{r.width}×{r.height}  ·  {r.fps:.1f} fps  ·  {r.n_frames:,} frames  ·  {format_time(r.duration_ms)}")
        info.setContentsMargins(0, 0, theme.SPACING[2], 0)
        info.setToolTip("\n".join(r.notes) if r.notes else "")
        sb.addPermanentWidget(info)
        sb.showMessage("Ready. Space plays and pauses, the arrow keys step.", 6000)

    def edit_mark(self, ident: str) -> None:
        """Show the form of a mark and put the cursor in its label (a double click on a mark of the timeline asks for this)."""
        self.marks.select(ident)
        d = self.docks["marks"]
        if not d.isVisible():
            d.show()
        d.raise_()
        self.marks_panel.refresh()
        self.marks_panel.focus_label()

    # ---- closing
    def closeEvent(self, ev) -> None:
        self.keeping.about_to_close()                          # (a question below runs the program's events: what closed together with this window stays as it was)
        self.marks_panel.apply_form()                                                                        # a label typed and not yet confirmed goes into the marks first (its focus-out comes too late)
        if not self.marks.flush() and self.isVisible() and not self.marks_actions.confirm_close(self):       # what waits is written now (bounded)
            self.keeping.stays()
            ev.ignore()                                                                                      # the person chose to stay: marks that could not be saved are not lost
            return
        self.marks.close()
        if self.settings is not None and self.isVisible():
            self.settings.save_window(self.saveGeometry(), self.capture_place())
        self.keeping.closing()                                   # before the video windows and floating panels are closed: that is not how the person left them
        for w in list(self.extra_windows):
            w.close()
        for d in self.docks.values():
            if d.isFloating():
                d.close()
        self.ctl.close()
        super().closeEvent(ev)


class LoadWindow(QWidget):
    """The window that is shown while a recording is opened: the file's name, a progress bar, what is being read, the rows and megabytes so far, the time that has
    passed and a Cancel button. The reading happens on a worker thread (loader.Loader), so this window stays alive (it repaints, moves and closes) the whole time.
    Closing it, or Cancel, stops the work at the next check without waiting for it. The bar moves in steps (one per table or signal): the existing readers have no
    progress inside a table, and the text says so by naming the table that is being read. The movement (IMU) table is the exception: it is parsed in pieces and the bar
    moves after every piece by the real share of its bytes (the text ends in "- 37 %"; see loader.py). The reading of the gaze and eye-state tables has no hook: the bar
    stands at the start of that step until it is done."""

    opened = Signal(object)                              # data.LoadedRecording, when everything is ready
    failed = Signal(str)                                 # a plain sentence
    abandoned = Signal()                                 # closed or cancelled before the end

    def __init__(self, zip_path, thememgr: ThemeManager | None = None, parent=None, *, loader: Loader | None = None, **loader_options):
        super().__init__(parent, Qt.WindowType.Window)
        import os
        self.setObjectName("LoadWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setWindowTitle("GazeWake - opening")
        self.setWindowIcon(icons.app_icon())
        self.zip_path = str(zip_path)
        self.finished_ok = False
        self.ticks = 0                                    # how often the GUI thread ran this window's timer: proof that the window was not blocked
        self._rows, self._bytes = 0, 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SPACING[3] + 8, theme.SPACING[3] + 4, theme.SPACING[3] + 8, theme.SPACING[3] + 4)
        lay.setSpacing(theme.SPACING[1])
        head = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(icons.logo_pixmap(40))
        head.addWidget(logo)
        title = QLabel("Opening " + os.path.basename(self.zip_path))
        title.setProperty("role", "title")
        head.addWidget(title, 1)
        lay.addLayout(head)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(10)
        lay.addSpacing(theme.SPACING[1])
        lay.addWidget(self.bar)
        self.stage = QLabel("Starting")
        lay.addWidget(self.stage)
        self.detail = QLabel("")
        self.detail.setProperty("role", "dim")
        lay.addWidget(self.detail)
        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.close)
        row.addWidget(self.cancel_btn)
        lay.addLayout(row)
        self.resize(520, 220)
        self.setMinimumWidth(420)
        self._elapsed = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)
        self.loader = loader if loader is not None else Loader(self.zip_path, parent=self, **loader_options)
        self.loader.progress.connect(self.on_progress)
        self.loader.loaded.connect(self._on_loaded)
        self.loader.failed.connect(self._on_failed)

    def start(self) -> None:
        self._elapsed.start()
        self._timer.start()
        self.loader.start()

    def on_progress(self, fraction: float, text: str, rows: int, nbytes: int) -> None:
        self.bar.setValue(int(round(fraction * 1000)))
        self.stage.setText(text)
        self._rows, self._bytes = rows, nbytes
        self._show_detail()

    def _show_detail(self) -> None:
        secs = self._elapsed.elapsed() / 1000.0 if self._elapsed.isValid() else 0.0
        parts = [f"{self._rows:,} rows"] if self._rows else []
        if self._bytes:
            parts.append(f"{self._bytes / 1e6:,.1f} MB read")
        parts.append(f"{secs:.0f} s")
        self.detail.setText("   |   ".join(parts))

    def _tick(self) -> None:
        self.ticks += 1
        self._show_detail()

    def _on_loaded(self, loaded) -> None:
        self.finished_ok = True
        self._timer.stop()
        self.bar.setValue(1000)
        self.opened.emit(loaded)

    def _on_failed(self, message: str) -> None:
        self._timer.stop()
        self.stage.setText(message)
        self.stage.setWordWrap(True)
        self.detail.setText("")
        self.cancel_btn.setText("Close")
        self.failed.emit(message)

    def closeEvent(self, ev) -> None:
        self._timer.stop()
        self.loader.cancel()                              # returns at once; the worker ends by itself at its next check (see loader.py)
        if not self.finished_ok:
            self.abandoned.emit()
        super().closeEvent(ev)


class Launcher(QObject):
    """Opens a zip the way the program does at start: a LoadWindow while the tables are read on a worker thread, then the MainWindow made from the result (its saved
    layout restored), then the LoadWindow closes. `failed(message)` when the file cannot be used; `abandoned()` when the person closed the LoadWindow."""

    ready = Signal(object)                               # the MainWindow
    failed = Signal(str)
    abandoned = Signal()

    def __init__(self, thememgr: ThemeManager, zip_path, settings_path=None, player_kind: str = "auto", parent=None, marks_dir=None, **loader_options):
        super().__init__(parent)
        self.thememgr, self.settings_path, self.player_kind = thememgr, settings_path, player_kind
        self.marks_dir = marks_dir
        self.window: MainWindow | None = None
        self.load_window = LoadWindow(zip_path, thememgr, **loader_options)
        self.load_window.opened.connect(self._opened)
        self.load_window.failed.connect(self.failed)
        self.load_window.abandoned.connect(self.abandoned)

    def start(self) -> None:
        self.load_window.show()
        self.load_window.start()

    def _opened(self, loaded) -> None:
        try:
            self.window = MainWindow(loaded.rec, self.thememgr, settings_path=self.settings_path, tracks=loaded.tracks, player_kind=self.player_kind, marks_dir=self.marks_dir)
        except Exception as e:                           # noqa: BLE001 - e.g. no video player can be made: say it in the window that is still open
            self.load_window._on_failed(str(e) or "The window could not be opened.")
            return
        self.window.fit_to_screen()
        self.window.restore_startup()
        self.window.show()
        self.load_window.hide()
        self.load_window.deleteLater()
        self.ready.emit(self.window)
