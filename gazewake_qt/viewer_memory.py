"""What the viewer window (`window.MainWindow`) remembers from one start to the next, in the person's settings file (ui_memory.py):

    gaze ring and gaze trail, the playing speed              written when the person chooses them
    the ticked signal tracks and event lanes                 by id, only what the person ticked or unticked; a track never seen keeps its default
    the map: colouring, follow, accuracy circle, grid        (the street map switch is `map/street_map`, as before)
    the Marks panel: list against form, column widths; the size of the labels dialog; the folders of the file choosers
    THE ARRANGEMENT: panels (shown, hidden, place, size, tabs, front tab, floating, the second scene video), the tool bar, the extra video windows, the place,
    size, screen and maximised state of the window. It is the arrangement "used the last time"; the layout that the person saves with "Save layout" is another
    thing and is never written from here.

WHEN THE ARRANGEMENT IS WRITTEN. Only after the window was shown and has settled (the gate opens), a moment after a change and when the window closes, and only what
differs from what was there when the gate opened or from the last writing: a start, whatever it shows, writes nothing by itself, a window that is closed before it has
settled writes nothing, and of two windows the one changed last wins. When what is shown is NOT what is remembered (it was cut to a small screen, the compact layout
took its place, a screen came or went, the program itself showed a panel), a moved or resized window changes only the remembered place: the remembered panels are
replaced only by a change that the person makes to the panels. "Reset layout" and the View menu's layout choices are remembered as "the default", which each start
takes for the screen it is on. Nothing is stored without a settings file.
"""
from __future__ import annotations

import contextlib
import functools

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QTabBar

from .controller import INTERVAL_KEYS, SPEEDS
from .ui_memory import Autosave, UiMemory

__all__ = ["ViewerMemory", "ARRANGEMENT_DELAY_MS", "MAX_TICKS"]

ARRANGEMENT_DELAY_MS = 700                      # how long after the last change the arrangement is written
MAX_TICKS = 2000                                # at most this many tracks are remembered as ticked or unticked (the oldest choice goes first)
MAX_ID = 300
GAZE, TRAIL, SPEED, TICKS = "viewer/gaze", "viewer/trail", "viewer/speed", "viewer/signals"
MAP = "viewer/map/"                             # + "mode", "follow", "circle", "grid"
_WATCHED = (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.WindowStateChange)


class ViewerMemory(QObject):
    """The memory of one viewer window; the window calls it (see window.py)."""

    _open = False                    # (a class value: while Qt takes a window apart, the filter can be asked after the object's own attributes are gone)

    def __init__(self, window):
        super().__init__(window)
        self.win = window
        self.settings = window.settings                  # window.LayoutSettings, or None: nothing is stored
        self.memory = self.settings.memory if self.settings is not None else UiMemory()
        self.is_default = True                           # the panels are a default arrangement, not one that the person made or that was restored
        self.differs = False                             # what is shown is not what is remembered: only what the person changes is written (see the module text)
        self._open = False                               # the gate: nothing of the arrangement is written while it is shut
        self._base: dict | None = None                   # the arrangement when the gate opened, or as last written
        self._dragged = False                            # the person dragged a border between panels since then
        self._pressed: bytes | None = None
        self._arranging: str | None = None               # "all" or "panels": Qt is still arranging what was just done, and that part is then taken as unchanged
        self._write_arranged = False                     # ... and what a layout action of the person made is written once more then
        self._whole: tuple | None = None                 # (snapshot, record) from before a panel or video window closed in this turn of the event loop
        self._closing = False                            # the main window is closing: only that writes now
        self._seen: set = set()                          # the ids of the tracks that this window has had
        self._later = Autosave(self.save, self, ARRANGEMENT_DELAY_MS)

    # ------------------------------------------------------------------------------------------------------------------------------ the choices
    def ticks(self) -> dict:
        """{track or lane id: ticked} of what the person has chosen so far."""
        stored = self.memory.get_data(TICKS, kind=dict) or {}
        return {k: v for k, v in stored.items() if isinstance(v, bool) and 0 < len(k) <= MAX_ID}

    def apply_playback(self, ctl) -> None:
        """Gaze ring and trail, speed and ticked tracks into the controller, before the panels and menus are made from it."""
        gaze, trail = self.memory.get_bool(GAZE, None), self.memory.get_bool(TRAIL, None)
        if gaze is not None or trail is not None:
            ctl.set_overlay(gaze=gaze, trail=trail)
        names = {f"{s:g}": s for s in SPEEDS}
        speed = self.memory.get_choice(SPEED, names)
        if speed is not None and names[speed] != ctl.speed:
            ctl.set_speed(names[speed])
        self._seen = {t.id for t in ctl.tracks}
        self._apply_ticks(ctl, self._seen | set(INTERVAL_KEYS))

    def _apply_ticks(self, ctl, ids) -> None:
        stored = self.ticks()
        for ident in sorted(ids):
            if ident in stored and ctl.is_visible(ident) != stored[ident]:
                ctl.set_visible(ident, stored[ident])

    def _tracks_changed(self) -> None:
        """A track that comes later (the phone speed of a GPS route) gets what the person chose for it."""
        ids = {t.id for t in self.win.ctl.tracks}
        new, self._seen = ids - self._seen, ids
        self._apply_ticks(self.win.ctl, new)

    def _ticked(self, ident: str, on: bool) -> None:
        stored = self.ticks()                            # read again: another window may have chosen something meanwhile
        stored.pop(ident, None)
        stored[ident] = bool(on)
        while len(stored) > MAX_TICKS:
            del stored[next(iter(stored))]
        self.memory.put_data(TICKS, stored)

    def _gaze_chosen(self, *_args) -> None:
        self.memory.put(GAZE, self.win.act_gaze.isChecked())

    def _trail_chosen(self, *_args) -> None:
        self.memory.put(TRAIL, self.win.act_trail.isChecked())

    def _speed_chosen(self, speed: float, *_args) -> None:
        self.memory.put(SPEED, f"{speed:g}")

    def _map_chosen(self, name: str, value) -> None:
        self.memory.put(MAP + name, value)

    def wire(self) -> None:
        """Give the panels what is remembered and listen to what the person chooses (called once, when the window is built)."""
        w = self.win
        w.act_gaze.triggered.connect(self._gaze_chosen)              # (`triggered`: the person's choice, never what the program sets)
        w.act_trail.triggered.connect(self._trail_chosen)
        for speed, action in w.speed_actions.items():
            action.triggered.connect(functools.partial(self._speed_chosen, speed))
        w.playback.speedChosen.connect(self._speed_chosen)
        w.signals_panel.chosen.connect(self._ticked)
        w.ctl.tracksChanged.connect(self._tracks_changed)
        w.map_panel.restore_choices(mode=self.memory.get_choice(MAP + "mode", ("plain", "speed", "accuracy")), follow=self.memory.get_bool(MAP + "follow", None),
                                    circle=self.memory.get_bool(MAP + "circle", None), grid=self.memory.get_bool(MAP + "grid", None))
        w.map_panel.choiceMade.connect(self._map_chosen)
        w.map_panel.memory = self.memory
        w.marks_actions.memory = self.memory
        w.marks_panel.remember(self.memory)
        w.toolbar.visibilityChanged.connect(self.touch)
        app = QGuiApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._quitting)

    # ------------------------------------------------------------------------------------------------------------------------------ watching the arrangement
    def watch(self, widget) -> None:
        """A panel or an extra video window: its moves, sizes and showing may change the arrangement."""
        widget.installEventFilter(self)
        for name in ("topLevelChanged", "dockLocationChanged", "visibilityChanged"):
            signal = getattr(widget, name, None)
            if signal is not None:
                signal.connect(self.touch)

    def eventFilter(self, obj, ev) -> bool:
        kind = ev.type()
        if kind == QEvent.Type.Close:
            if self._open and obj.isWindow():            # a floating panel or a video window (a docked panel is only ever closed by the person)
                self._part_closes()
        elif kind in _WATCHED:
            self.touch()
        return False

    # When Windows ends the sign-in, or the program is told to quit, Qt closes every window in an order of its own: floating panels and extra video windows can go
    # before the main window. When the main window closes in the same turn of the event loop as one of them, what is kept is the arrangement from before the first;
    # what the person closes alone is seen at the next turn, as every change is.
    def _part_closes(self) -> None:
        """A floating panel or an extra video window is about to close."""
        if self._whole is None:
            self._whole = (self.snapshot(), self._record())
            QTimer.singleShot(0, self, self._part_closed)

    def _part_closed(self) -> None:
        if not self._closing:
            self._whole = None

    def about_to_close(self) -> None:
        """The main window is asked to close (it may still stay)."""
        self._closing = True
        self._later.cancel()

    def stays(self) -> None:
        """The main window was not closed after all."""
        self._closing, self._whole = False, None
        self.touch()

    def window_event(self, ev) -> None:
        """An event of the main window itself, after the window dealt with it."""
        kind = ev.type()
        if kind in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowStateChange):
            self.touch()
        elif not self._open:
            return
        elif kind == QEvent.Type.MouseButtonPress:                  # perhaps on a border between panels: Qt gives those presses to the main window
            self._pressed = self._state()
        elif kind == QEvent.Type.MouseButtonRelease and self._pressed is not None:
            QTimer.singleShot(0, self, self._released)              # (Qt moves a border a turn of the event loop after the pointer)

    def _released(self) -> None:
        before, self._pressed = self._pressed, None
        if self._open and before is not None and self._state() != before:
            self._dragged = True
            self.touch()

    def touch(self, *_args) -> None:
        """Something may have changed: look in a moment."""
        if self._open and self.settings is not None:
            self._later.touch()

    # ------------------------------------------------------------------------------------------------------------------------------ what there is now
    def _state(self) -> bytes:
        from .window import STATE_VERSION
        return bytes(self.win.saveState(STATE_VERSION))

    def _structure(self) -> tuple:
        """The arrangement without the sizes of the docked panels: the layout mode, the tool bar, which panels are shown, hidden, floating (and where), the area and the
        tab group of each, the order of the docked ones and of the tabs. It does not change when the panels merely give each other room."""
        win = self.win
        parts: list = [win._layout_mode, not win.toolbar.isHidden()]
        docked = []
        for key, d in win.docks.items():
            hidden, floating = d.isHidden(), d.isFloating()
            parts.append((key, hidden, floating, 0 if floating else int(win.dockWidgetArea(d).value),
                          tuple(d.geometry().getRect()) if floating and not hidden else None, tuple(sorted(x.objectName() for x in win.tabifiedDockWidgets(d)))))
            if not hidden and not floating and d.x() >= 0 and d.y() >= 0:      # (Qt puts the tabs that are behind outside the window)
                docked.append((d.y(), d.x(), key))
        parts.append(tuple(key for _y, _x, key in sorted(docked)))
        bars = win.findChildren(QTabBar, options=Qt.FindChildOption.FindDirectChildrenOnly)
        parts.append(tuple(sorted(tuple(b.tabText(i) for i in range(b.count())) for b in bars if not b.isHidden())))
        return tuple(parts)

    @staticmethod
    def _place_key(place: dict) -> tuple:
        return (place["rect"].as_tuple(), place.get("screen"), bool(place.get("maximized")))

    def _screens(self) -> tuple:
        return tuple((s.name, s.geometry.as_tuple(), s.available.as_tuple(), s.dpr) for s in self.win._screens())

    def snapshot(self) -> dict:
        return {"state": self._state(), "structure": self._structure(), "place": self._place_key(self.win.capture_place()),
                "windows": tuple(self._place_key(w.place()) for w in self.win.extra_windows), "screens": self._screens()}

    def _record(self) -> dict:
        win = self.win
        return {"kind": "default" if self.is_default else "saved", "mode": win._layout_mode, "state": self._state(), "place": win.capture_place(),
                "windows": [w.place() for w in win.extra_windows]}

    # ------------------------------------------------------------------------------------------------------------------------------ the gate
    @property
    def is_open(self) -> bool:
        return self._open

    def shown(self) -> None:
        """The window is shown: the gate opens when what showing arranges has happened (two turns of the event loop)."""
        self._closing = False
        if self.settings is not None and not self._open:
            QTimer.singleShot(0, self, self._settle)

    def _settle(self) -> None:
        QTimer.singleShot(0, self, self._open_gate)

    def _open_gate(self) -> None:
        if not self._open and self.win.isVisible():
            self._base = self.snapshot()
            self._dragged, self._pressed = False, None
            self._open = True

    def closing(self) -> None:
        """The window is closing (it is still whole): write what changed, then shut the gate, so that what closing does to the panels and video windows is not kept."""
        if self._open:
            self._later.cancel()
            self.save(closing=True)
            self._open = False
        self._whole = None
        self.win.marks_panel.flush_memory()

    def _quitting(self) -> None:
        if self._open:
            self.save(closing=True)

    # ------------------------------------------------------------------------------------------------------------------------------ writing
    def save(self, closing: bool = False) -> None:
        """Write what differs from the arrangement as it was (see the module text)."""
        win = self.win
        if not self._open or self.settings is None or not win.isVisible() or (self._closing and not closing):
            return
        if self._arranging is not None:
            if not closing:
                self._later.touch()
                return
            self._arranged()
        if not closing:
            if win.isMinimized():
                return                                   # looked at again when it comes back
            if QGuiApplication.mouseButtons() != Qt.MouseButton.NoButton:
                self._later.touch()                      # in the middle of a drag
                return
        whole = self._whole if closing else None         # as it was before other windows closed together with this one
        base, now = self._base, whole[0] if whole else self.snapshot()
        if now["screens"] != base["screens"]:            # a screen came, went or changed: what moved was moved by that, not by the person
            self.screens_changed()
            return
        panels = now["structure"] != base["structure"] or self._dragged
        strict = self.differs or win.isFullScreen()
        panels_write = panels if strict else (panels or now["state"] != base["state"])
        place, windows = now["place"] != base["place"], now["windows"] != base["windows"]
        if not (panels_write or place or windows):
            return
        if panels_write:
            self.is_default = False                      # (sizes that differ from the default's are kept as they are)
        record = dict(whole[1], kind="default" if self.is_default else "saved") if whole else self._record()
        if strict and not panels_write:                  # only the place of a window: the remembered panels stay
            stored = self.settings.load_last()
            if stored is not None:
                if place:
                    stored["place"] = record["place"]
                if windows:
                    stored["windows"] = record["windows"]
                self.settings.save_last(stored)
        else:
            self.settings.save_last(record)
            self.differs = False
        self._base, self._dragged = now, False

    def _take_as_unchanged(self, what: str) -> None:
        """What there is now ("all" of the arrangement, or the "panels" only, so that a move of the window is still written) was not the person's change. Qt
        finishes arranging in the next turns of the event loop: what changes there belongs to it, and it is taken once more then."""
        if not self._open:
            return
        if what == "all" or self._arranging is None:
            self._arranging = what
        self._take(self._arranging)
        QTimer.singleShot(0, self, self._arranging_on)

    def _arranging_on(self) -> None:
        QTimer.singleShot(0, self, self._arranged)

    def _arranged(self) -> None:
        what, self._arranging = self._arranging, None
        if what is not None and self._open:
            if self._write_arranged:
                self._write_arranged = False
                self.settings.save_last(self._record())
            self._take(what)

    def _take(self, what: str) -> None:
        if what == "all":
            self._later.cancel()
            self._base = self.snapshot()
        else:
            self._base.update(state=self._state(), structure=self._structure())
            self._later.touch()
        self._dragged = False

    def screens_changed(self) -> None:
        """The screens are other ones: what is shown now was arranged by the program."""
        if self._open and self._screens() != self._base["screens"]:
            self.differs = True
            self._take_as_unchanged("all")

    def substituted(self) -> None:
        """While the program ran, the compact layout took the place of the panels (they did not fit a screen): not the person's change of the panels."""
        if self._open:
            self.differs = True
            self._take_as_unchanged("panels")            # (a move of the window that led here is still to be written)

    @contextlib.contextmanager
    def program_change(self):
        """Around something that the program itself does to the panels (a route given on the command line or by the study window shows the map): it is not kept as
        the person's change, also while the window is still settling."""
        if self._open:
            self._later.flush()                          # what the person changed before is written first
        before = self._structure()
        try:
            yield
        finally:
            if self._structure() != before:
                self.differs = True
                self._take_as_unchanged("all")           # (nothing to take while the gate is shut: it takes what there is when it opens)

    # ------------------------------------------------------------------------------------------------------------------------------ the person's layout actions
    def keep_default(self) -> None:
        """"Reset layout" or a layout choice: the default is what is remembered, at once."""
        self.is_default, self.differs = True, False
        self._keep_now()

    def layout_restored(self, substituted: bool) -> None:
        """The saved layout was restored, by the start or by the person (then, with the gate open, it is at once what is remembered)."""
        self.is_default = False
        if self._open:
            self.differs = False
            self._keep_now()
        else:
            self.differs = substituted

    def _keep_now(self) -> None:
        if not self._open or self.settings is None:
            return
        self.settings.save_last(self._record())          # at once, and again when Qt has finished arranging it
        self._write_arranged = True
        self._take_as_unchanged("all")
