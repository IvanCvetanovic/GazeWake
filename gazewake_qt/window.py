"""The main window of the Qt prototype: a QMainWindow whose panels are QDockWidgets (Scene video, Signals timeline, Signals list, Map, Playback bar, and a hidden
second Scene video). Panels can be dragged around, tabbed, floated and shown again from the View menu; nested docks are allowed. The layout can be saved, restored
and reset (QMainWindow.saveState and restoreState, kept in a local settings file). One `Controller` (one decoder, one clock) feeds every video view: the one in
its dock, the one in the second dock (floating) and the ones in separate top-level windows.

Keys (application wide, so they also work in a floating panel and in a second window):
    Space          play or pause (not while a signal check row has the focus: there Space toggles the row)
    Left, Right    one frame back or forward (the video pauses)
    Shift+Left, Shift+Right    one second back or forward
    Home           show the whole recording in the timeline
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QEvent, QPoint, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QDockWidget, QLabel, QLayout, QMainWindow, QMenu, QSizePolicy, QTabBar, QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget)

from . import icons, theme
from .appearance import ThemeManager
from .controller import SPEEDS, Controller
from .panels import DockTitleBar, MapPlaceholder, PanelBody, PlaybackBar, SignalsPanel
from .scale import format_time
from .timeline import TimelineView
from .video_view import VideoView

__all__ = ["MainWindow", "VideoWindow", "LayoutSettings", "STATE_VERSION", "DOCK_TITLES", "DEFAULT_WINDOW_SIZE"]

STATE_VERSION = 1
DEFAULT_WINDOW_SIZE = QSize(1480, 940)
DOCK_TITLES = {"video": "Scene video", "video2": "Scene video 2", "timeline": "Signals timeline", "signals": "Signals", "map": "Map", "playback": "Playback"}


class LayoutSettings:
    """The local settings file (INI) with the saved layout and the theme choice."""

    def __init__(self, path):
        self.path = str(path)
        self.q = QSettings(self.path, QSettings.Format.IniFormat)

    def save_layout(self, state: QByteArray, geometry: QByteArray) -> None:
        self.q.setValue("layout/state", state)
        self.q.setValue("layout/geometry", geometry)
        self.q.setValue("layout/version", STATE_VERSION)
        self.q.sync()

    def load_layout(self):
        state = self.q.value("layout/state")
        if not isinstance(state, QByteArray) or state.isEmpty() or int(self.q.value("layout/version", 0) or 0) != STATE_VERSION:
            return None
        geo = self.q.value("layout/geometry")
        return state, geo if isinstance(geo, QByteArray) else QByteArray()

    def theme_choice(self, default: str = "system") -> str:
        v = str(self.q.value("appearance/theme", default))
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

    def closeEvent(self, ev) -> None:
        self.closed.emit(self)
        super().closeEvent(ev)


class MainWindow(QMainWindow):
    def __init__(self, rec, thememgr: ThemeManager, settings_path=None, controller: Controller | None = None, parent=None):
        super().__init__(parent)
        self.rec, self.thememgr = rec, thememgr
        self.ctl = controller or Controller(rec)
        self.settings = LayoutSettings(settings_path) if settings_path else None
        self.docks: dict[str, QDockWidget] = {}
        self.extra_windows: list[VideoWindow] = []
        self._sized = False
        self.setWindowTitle(f"GazeWake  –  {rec.label}")
        self.setWindowIcon(icons.app_icon())
        self.setObjectName("MainWindow")
        self.setDockNestingEnabled(True)
        self.setTabPosition(Qt.DockWidgetArea.AllDockWidgetAreas, QTabWidget.TabPosition.North)
        self.setCentralWidget(EmptyCentral())
        self.resize(DEFAULT_WINDOW_SIZE)

        self.video_view = VideoView(self.ctl, thememgr, title="")
        self.video2_view = VideoView(self.ctl, thememgr, title="View 2")
        self.timeline = TimelineView(self.ctl, thememgr)
        self.signals_panel = SignalsPanel(self.ctl, thememgr)
        self.map_panel = MapPlaceholder(thememgr)
        self.playback = PlaybackBar(self.ctl, thememgr)
        for key, widget in (("video", self.video_view), ("video2", self.video2_view), ("timeline", self.timeline), ("signals", self.signals_panel),
                            ("map", self.map_panel), ("playback", self.playback)):
            self._make_dock(key, widget)
        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._build_status()
        self.apply_default_layout()
        self.ctl.errorOccurred.connect(lambda msg: self.statusBar().showMessage(msg, 8000))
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
        self.docks[key] = d
        return d

    def apply_default_layout(self) -> None:
        """The arrangement at start and after 'Reset layout': signals list | scene video | map in the top row, the timeline below, the playback bar at the bottom.
        The second scene video is hidden (View menu)."""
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
        D["video2"].setFloating(False)
        D["video2"].hide()
        self._apply_default_sizes()

    def _apply_default_sizes(self) -> None:
        D = self.docks
        w, h = self.width(), self.height()
        side = 270
        self.resizeDocks([D["signals"], D["video"], D["map"]], [side, max(400, w - 2 * side - 40), side + 40], Qt.Orientation.Horizontal)
        timeline_h = 310
        play_h = 96
        self.resizeDocks([D["video"], D["timeline"], D["playback"]], [max(260, h - timeline_h - play_h - 150), timeline_h, play_h], Qt.Orientation.Vertical)

    def fix_tab_bars(self) -> None:
        """The tab bars of tabbed panels are made by Qt on demand; with a style sheet's padding they cut short names ("Sign..."), so they get no eliding."""
        for bar in self.findChildren(QTabBar):
            if bar.elideMode() != Qt.TextElideMode.ElideNone:
                bar.setElideMode(Qt.TextElideMode.ElideNone)

    def event(self, ev) -> bool:
        done = super().event(ev)
        if ev.type() in (QEvent.Type.LayoutRequest, QEvent.Type.ChildAdded):
            self.fix_tab_bars()
        return done

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        if not self._sized:
            self._sized = True
            QTimer.singleShot(0, self._apply_default_sizes)

    def show_second_video_dock(self) -> QDockWidget:
        """The second scene video as a floating panel next to the main window (it is fed by the same controller)."""
        d = self.docks["video2"]
        d.setFloating(True)
        d.resize(520, 420)
        g = self.geometry()
        d.move(g.center() - QPoint(260, 210) + QPoint(60, 40))
        d.show()
        d.raise_()
        return d

    def new_video_window(self) -> VideoWindow:
        n = len(self.extra_windows) + 2
        w = VideoWindow(self.ctl, self.thememgr, f"Scene video {n}")
        w.view.title = f"Window {n}"
        w.closed.connect(lambda win: self.extra_windows.remove(win) if win in self.extra_windows else None)
        self.extra_windows.append(w)
        g = self.geometry()
        w.move(g.right() - 200, g.top() + 80)
        w.show()
        return w

    def video_views(self) -> list[VideoView]:
        """Every scene video view that exists: in its dock, in the second dock and in separate windows."""
        return [self.video_view, self.video2_view] + [w.view for w in self.extra_windows]

    # ---- layout save, restore, reset
    def layout_snapshot(self) -> dict:
        """What the arrangement is, in plain values (for comparing before and after a restore): per panel floating, visible, dock area and tab group."""
        snap = {}
        for key, d in self.docks.items():
            snap[key] = {"floating": d.isFloating(), "visible": d.isVisible() or d.isFloating() and not d.isHidden(), "area": int(self.dockWidgetArea(d).value),
                         "tabbed_with": sorted(x.objectName() for x in self.tabifiedDockWidgets(d))}
        return snap

    def save_layout(self) -> QByteArray:
        state = self.saveState(STATE_VERSION)
        if self.settings is not None:
            self.settings.save_layout(state, self.saveGeometry())
        self.statusBar().showMessage("Layout saved.", 4000)
        return state

    def restore_layout(self) -> bool:
        if self.settings is None:
            return False
        loaded = self.settings.load_layout()
        if loaded is None:
            self.statusBar().showMessage("There is no saved layout yet.", 4000)
            return False
        state, geometry = loaded
        ok = self.restoreState(state, STATE_VERSION)
        self.fix_tab_bars()
        self.statusBar().showMessage("Layout restored." if ok else "The saved layout could not be restored.", 4000)
        return bool(ok)

    def reset_layout(self) -> None:
        self.apply_default_layout()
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
        self.act_save = self._action("Save layout", self.save_layout, "Ctrl+Shift+S", tip="Remember where the panels are")
        self.act_restore = self._action("Restore layout", self.restore_layout, tip="Go back to the saved layout")
        self.act_reset = self._action("Reset layout", self.reset_layout, tip="The arrangement the program starts with")
        self.act_quit = self._action("Quit", self.close, "Ctrl+Q")
        self.theme_group = QActionGroup(self)
        self.theme_actions = {}
        for choice, text in (("light", "Light"), ("dark", "Dark"), ("system", "Follow the system")):
            a = self._action(text, lambda on, ch=choice: on and self.set_theme(ch), checkable=True, checked=self.thememgr.choice == choice)
            self.theme_group.addAction(a)
            self.theme_actions[choice] = a

    def set_theme(self, choice: str) -> None:
        self.thememgr.set_choice(choice)
        self.theme_actions[choice].setChecked(True)
        if self.settings is not None:
            self.settings.set_theme_choice(choice)

    def _build_menus(self) -> None:
        mb = self.menuBar()
        m = mb.addMenu("&File")
        m.addAction(self.act_quit)
        self.menu_view = mb.addMenu("&View")
        for key in ("video", "timeline", "signals", "map", "playback"):
            self.menu_view.addAction(self.docks[key].toggleViewAction())
        self.menu_view.addAction(self.act_video2)
        self.menu_view.addAction(self.act_window)
        self.menu_view.addSeparator()
        self.menu_view.addAction(self.act_gaze)
        self.menu_view.addAction(self.act_trail)
        self.menu_view.addAction(self.act_whole)
        m = mb.addMenu("&Playback")
        for a in (self.act_play, self.act_back, self.act_fwd, self.act_back_s, self.act_fwd_s):
            m.addAction(a)
        m.addSeparator()
        sp = m.addMenu("Speed")
        for a in self.speed_actions.values():
            sp.addAction(a)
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

    def _build_status(self) -> None:
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        r = self.rec
        info = QLabel(f"{r.width}×{r.height}  ·  {r.fps:.1f} fps  ·  {r.n_frames:,} frames  ·  {format_time(r.duration_ms)}")
        info.setContentsMargins(0, 0, theme.SPACING[2], 0)
        info.setToolTip("\n".join(r.notes) if r.notes else "")
        sb.addPermanentWidget(info)
        sb.showMessage("Ready. Space plays and pauses, the arrow keys step.", 6000)

    # ---- closing
    def closeEvent(self, ev) -> None:
        for w in list(self.extra_windows):
            w.close()
        for d in self.docks.values():
            if d.isFloating():
                d.close()
        self.ctl.close()
        super().closeEvent(ev)
