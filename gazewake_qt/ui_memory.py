"""What the person changes in the desktop app is still there the next time: the shared helpers of that memory.

Everything goes into the person's settings file (the INI file of `window.LayoutSettings`, which the study window opens too), under names that begin with "ui/", so that
what the program stored before is not touched. Nothing here raises because of what the file holds: a value that is missing, damaged, of another kind or written by a
newer version is ignored and the default is used. A settings file that cannot be written costs nothing but the memory. Without a settings file (`UiMemory()`,
`UiMemory.for_path(None)`) nothing is stored.

    memory = UiMemory.for_path(settings_path)              # or UiMemory(the QSettings that the window has already)
    memory.put("study/whole_day", True)                    # then: memory.get_bool("study/whole_day", False)
    memory.put("compare/tab", 2)                           # then: memory.get_int("compare/tab", 0, 0, 3)
    memory.put("export/kind", "excel")                     # then: memory.get_choice("export/kind", ("excel", "standard"))
    memory.put_data("compare/overview", ["a", "b"])        # then: memory.get_data("compare/overview", kind=list)   (check the entries too)
    memory.forget("compare/overview")
    start = memory.folder("export", usual_start)           # the folder where this file chooser was used last, else `usual_start`
    memory.remember_folder("export", chosen_file)          # is_folder=True when a folder was chosen; call it once a choice was made

    keeper = keep_window(window, memory, "study/window")                 # size, place, screen and maximised state
    keeper = keep_window(dialog, memory, "dialogs/fix", place=False)     # the size only
    keeper.restore()                                       # after the window got its default size; the result is fitted to the screens that exist now
    keep_splitter(splitter, memory, "study/split")                       # restored at once, kept after the person drags the handle
    columns = keep_columns(table.horizontalHeader(), memory, "study/columns", (0, 2, 3))     # only the columns that can be dragged
    columns.apply()                                        # again after code of the program has set widths of its own

The keepers belong to the widget they watch (no reference has to be kept) and need no call at the end.

WHEN SOMETHING IS WRITTEN. A choice: at the moment the person makes it (record the person's own signals such as `clicked`, `activated` or `triggered`, or guard what the
program sets itself). A size or place: only after the window has been shown and has settled, only when it differs from what it had then or at the last writing (so a start
with a default, or with a size that was cut to a small screen, never replaces what is remembered), a moment after the change and when the window closes. Never while a
window is being built. With several windows, the one changed last wins.
"""
from __future__ import annotations

import json
import os

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QRect, QSettings, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from gazewake import localpath

from . import screens

__all__ = ["UiMemory", "Autosave", "WindowKeeper", "SplitterKeeper", "ColumnKeeper", "keep_window", "keep_splitter", "keep_columns", "PREFIX", "FORMAT",
           "SAVE_DELAY_MS", "margins_of", "real_screen_infos", "screen_infos", "from_qrect", "to_qrect", "capture_place", "apply_place", "place_to_data",
           "place_from_data"]

PREFIX = "ui/"                                           # every name that this module writes begins with it
FORMAT = 1                                               # of the structured values (`put_data`); another number is ignored
SAVE_DELAY_MS = 600                                      # how long after the last change of a size it is written
MAX_TEXT = 4096                                          # the longest plain text that is read back
MAX_DATA = 400_000                                       # the longest structured value that is read back
MAX_SPLIT = 100_000                                      # the largest size of one part of a splitter that is read back
MIN_COLUMN, MAX_COLUMN = 24, 1600                        # a column width outside this is not restored (a column of no width could not be grabbed)


# ---------------------------------------------------------------------------------------------------------------------------------- the file
class UiMemory:
    """Typed access to the settings file that never raises. Names are given without the "ui/" in front."""

    def __init__(self, settings: QSettings | None = None):
        self.q = settings

    @classmethod
    def for_path(cls, path) -> "UiMemory":
        return cls(QSettings(str(path), QSettings.Format.IniFormat) if path else None)

    @property
    def stores(self) -> bool:
        """Is there a settings file at all?"""
        return self.q is not None

    def raw(self, key: str, default=None):
        """Any value of the file by its full name (also the program's older entries); `default` when it is not there or cannot be read."""
        if self.q is None:
            return default
        try:
            value = self.q.value(key, default)
        except Exception:                                # noqa: BLE001 - a settings file from anywhere must never end the program
            return default
        return default if value is None else value

    def value(self, name: str, default=None):
        return self.raw(PREFIX + name, default)

    def get_bool(self, name: str, default=False):
        v = self.value(name)
        if isinstance(v, bool):
            return v
        if isinstance(v, str) and v.strip().lower() in ("true", "false"):
            return v.strip().lower() == "true"
        return default

    def get_int(self, name: str, default, lowest: int, highest: int):
        v = self.value(name)
        if isinstance(v, bool) or not isinstance(v, (int, str)):
            return default
        try:
            n = int(v)
        except ValueError:
            return default
        return n if lowest <= n <= highest else default

    def get_text(self, name: str, default="", longest: int = MAX_TEXT):
        v = self.value(name)
        return v if isinstance(v, str) and len(v) <= longest and "\0" not in v else default

    def get_choice(self, name: str, allowed, default=None):
        """The stored text when it is one of `allowed`, else `default`."""
        v = self.value(name)
        return v if isinstance(v, str) and v in tuple(allowed) else default

    def get_data(self, name: str, default=None, kind: type | None = None):
        """A value written with `put_data`; `default` when there is none, it is damaged, of another version, or not of the type `kind`."""
        text = self.value(name)
        if not isinstance(text, str) or len(text) > MAX_DATA:
            return default
        try:
            box = json.loads(text)
        except (ValueError, RecursionError):
            return default
        if not isinstance(box, dict) or type(box.get("v")) is not int or box["v"] != FORMAT or "d" not in box:
            return default
        return box["d"] if kind is None or isinstance(box["d"], kind) else default

    def put(self, name: str, value) -> None:
        """Keep a True or False, a whole number or a text."""
        if not isinstance(value, (bool, int, str)):
            raise TypeError(f"only bool, int and str can be kept, not {type(value).__name__}")
        self._write(name, value)

    def put_data(self, name: str, data) -> None:
        """Keep lists and dictionaries of plain values (as versioned JSON text)."""
        self._write(name, json.dumps({"v": FORMAT, "d": data}, ensure_ascii=True, allow_nan=False, separators=(",", ":")))

    def forget(self, name: str) -> None:
        if self.q is None:
            return
        try:
            self.q.remove(PREFIX + name)
            self.q.sync()
        except Exception:                                # noqa: BLE001
            pass

    def _write(self, name: str, value) -> None:
        if self.q is None:
            return
        try:
            self.q.setValue(PREFIX + name, value)
            self.q.sync()                                # (a file that cannot be written: Qt notes it and goes on)
        except Exception:                                # noqa: BLE001 - what cannot be remembered is forgotten, nothing else happens
            pass

    # ---- the folders of the file choosers
    def folder(self, name: str, default: str = "") -> str:
        """The folder where the chooser `name` was used last, else `default`: also when that folder is not there any more. A folder on a network is never offered,
        nor asked for (it is judged by its text, and a link by where it says it leads, before the folder itself is looked at)."""
        v = self.get_text("folders/" + name)
        if not v or not os.path.isabs(v) or localpath.is_network_path(v) or localpath.link_points_to_network(v):
            return default
        return v if os.path.isdir(v) else default

    def remember_folder(self, name: str, chosen, is_folder: bool = False) -> None:
        """Keep the folder of what the person chose: the folder of the file `chosen`, or `chosen` itself with `is_folder`."""
        try:
            text = os.fsdecode(os.fspath(chosen))
        except (TypeError, ValueError):
            return
        if not text or localpath.is_network_path(text) or not os.path.isabs(text):
            return
        folder = text if is_folder else os.path.dirname(text)
        if len(folder) <= MAX_TEXT:
            self.put("folders/" + name, os.path.normpath(folder))


# ---------------------------------------------------------------------------------------------------------------------------------- screens and places
def from_qrect(q: QRect) -> screens.Rect:
    return screens.Rect(q.x(), q.y(), q.width(), q.height())


def to_qrect(r: screens.Rect) -> QRect:
    return QRect(r.x, r.y, r.w, r.h)


def margins_of(widget: QWidget, fallback: bool = True) -> screens.Margins:
    """The frame around a top-level window's client area (title bar and borders), measured from its frame geometry. With `fallback` (windows with a native frame) it is
    never smaller than screens.FRAME_FALLBACK: before a window has been shown its frame is unknown (the frame geometry equals the geometry), and on a real desktop a
    window has a title bar of about 31 pixels whatever the offscreen platform says."""
    fg, g = widget.frameGeometry(), widget.geometry()
    m = screens.Margins(g.x() - fg.x(), g.y() - fg.y(), fg.right() - g.right(), fg.bottom() - g.bottom())
    if not fallback:
        return m
    f = screens.FRAME_FALLBACK
    return screens.Margins(max(m.left, f.left), max(m.top, f.top), max(m.right, f.right), max(m.bottom, f.bottom))


def real_screen_infos() -> list:
    """The screens of the platform as `screens.ScreenInfo` objects in logical pixels; empty when the program has no screen."""
    primary = QGuiApplication.primaryScreen()
    return [screens.ScreenInfo(s.name(), from_qrect(s.geometry()), from_qrect(s.availableGeometry()), float(s.devicePixelRatio()), s == primary)
            for s in QGuiApplication.screens()]


def screen_infos() -> list:
    """The screens the windows are fitted to (what the pure functions of screens.py are given): the platform's screens, unless the environment variable
    GAZEWAKE_QT_SCREEN holds a virtual one ("2560x1440" or "1366x768@1.5", see screens.parse_screen_spec). The headless platform's own screen is a fixed 800 x 800 and says
    nothing about a laptop, so a headless run that opens windows of 1480 x 940 names a screen itself (`appearance.prepare_offscreen(screen=...)`, `--screen` of the self test;
    `appearance.prepare_offscreen()` alone leaves the variable as it is). A test that wants other screens gives the window another provider (`window.screens_provider =
    lambda: [...]`)."""
    virtual = screens.parse_screen_spec(os.environ.get("GAZEWAKE_QT_SCREEN", ""))
    return virtual if virtual else real_screen_infos()


def capture_place(window: QWidget, infos=None) -> dict:
    """Where a top-level window is, as plain values: the rectangle of its client area (the NORMAL one while it is maximised or full screen), the screen it is on,
    whether it is maximised and the screen's scale."""
    rect = from_qrect(window.geometry())
    if window.isMaximized() or window.isFullScreen():
        normal = from_qrect(window.normalGeometry())
        rect = rect if normal.is_empty else normal
    info = screens.screen_for_rect(screens.inflate(rect, margins_of(window)), screen_infos() if infos is None else infos)
    return {"rect": rect, "screen": info.name if info else "", "screen_geometry": info.geometry if info else None, "maximized": window.isMaximized(),
            "dpr": info.dpr if info else 1.0}


def apply_place(window: QWidget, place: dict, infos=None) -> None:
    """Put a top-level window where `place` says, on a screen that exists now: its own screen when that is still there, else the one that holds most of it, else the
    primary one; cut to the screen when it is bigger, never half outside; maximised when it was."""
    m = margins_of(window)
    outer = screens.inflate(place["rect"], m)
    # Qt makes a window at least as large as its smallest size, so a place that is remembered smaller is moved onto the screen with THAT size, not left hanging off
    own, asked = window.minimumSize(), window.minimumSizeHint()
    least = (max(0, own.width() or asked.width()) + m.width, max(0, own.height() or asked.height()) + m.height)
    new, info = screens.restore_rect(outer, screen_infos() if infos is None else infos, saved_screen=place.get("screen") or "",
                                     saved_screen_geometry=place.get("screen_geometry"), min_size=least)
    window.setGeometry(to_qrect(screens.deflate(new, m)) if info is not None else to_qrect(place["rect"]))
    if place.get("maximized"):
        window.setWindowState(window.windowState() | Qt.WindowState.WindowMaximized)


def place_to_data(place: dict) -> dict:
    """A place as the values that `put_data` keeps."""
    sg = place.get("screen_geometry")
    return {"rect": screens.rect_to_text(place["rect"]), "screen": str(place.get("screen") or ""),
            "screen_geometry": screens.rect_to_text(sg) if sg is not None else "", "maximized": bool(place.get("maximized")), "dpr": float(place.get("dpr") or 1.0)}


def place_from_data(data) -> dict | None:
    """The place that `place_to_data` wrote, None for anything that is not one."""
    if not isinstance(data, dict) or not isinstance(data.get("rect"), str):
        return None
    rect = screens.rect_from_text(data["rect"])
    if rect is None or rect.is_empty:
        return None
    name, sg, dpr = data.get("screen"), data.get("screen_geometry"), data.get("dpr")
    return {"rect": rect, "screen": name if isinstance(name, str) and len(name) <= MAX_TEXT else "",
            "screen_geometry": screens.rect_from_text(sg) if isinstance(sg, str) else None, "maximized": data.get("maximized") is True,
            "dpr": float(dpr) if type(dpr) in (int, float) and 0 < dpr < 100 else 1.0}


# ---------------------------------------------------------------------------------------------------------------------------------- saving a moment later
class Autosave(QObject):
    """Calls `write` a moment after the last `touch()`; `flush()` calls it at once when one is waiting (also when the program ends)."""

    def __init__(self, write, parent: QObject | None = None, delay_ms: int = SAVE_DELAY_MS):
        super().__init__(parent)
        self._write = write
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(int(delay_ms))
        self._timer.timeout.connect(self._fire)
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.flush)

    @property
    def waiting(self) -> bool:
        return self._timer.isActive()

    def touch(self) -> None:
        self._timer.start()

    def cancel(self) -> None:
        self._timer.stop()

    def flush(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self._fire()

    def _fire(self) -> None:
        try:
            self._write()
        except RuntimeError:                             # a Qt object that was to be read is deleted already: nothing is left to write
            pass


class WindowKeeper(QObject):
    """Keeps the size of a window or dialog, with `place` also where it is, on which screen and whether it is maximised. See the module's own text."""

    window = None                  # (a class value in each keeper: while Qt takes a window apart, a filter can be asked after the keeper's own attributes are gone)

    def __init__(self, window: QWidget, memory: UiMemory, name: str, *, place: bool = True, screens_provider=None, delay_ms: int = SAVE_DELAY_MS):
        super().__init__(window)
        self.window, self.memory, self.name, self.with_place = window, memory, name, place
        self.screens_provider = screens_provider if screens_provider is not None else screen_infos
        self.ready = False                               # shown and settled: only then is anything written
        self._base = None                                # what it had when it became ready, or what was written last
        self._later = Autosave(self.save, self, delay_ms)
        window.installEventFilter(self)
        if window.isVisible():
            self._schedule_open()

    def _data(self) -> dict:
        place = capture_place(self.window, self.screens_provider())
        if self.with_place:
            return place_to_data(place)
        return {"size": [place["rect"].w, place["rect"].h]}

    def restore(self) -> bool:
        """Give the window what is remembered, fitted to the screens that exist now. False when nothing usable is remembered (the window is left as it is)."""
        data = self.memory.get_data(self.name, kind=dict)
        if data is None:
            return False
        infos = screens.usable_screens(self.screens_provider())
        if self.with_place:
            place = place_from_data(data)
            if place is None:
                return False
            apply_place(self.window, place, infos)
            return True
        size = data.get("size")
        if not (isinstance(size, list) and len(size) == 2 and all(type(v) is int and 0 < v <= MAX_SPLIT for v in size)):
            return False
        w, h = size
        of = self.window.parentWidget().window() if self.window.parentWidget() is not None else self.window
        info = screens.screen_for_rect(from_qrect(of.geometry()), infos)
        if info is not None:
            m = margins_of(self.window)
            w, h = min(w, max(1, info.available.w - m.width)), min(h, max(1, info.available.h - m.height))
        self.window.resize(w, h)
        return True

    def save(self) -> None:
        """Write what the window has now, when it differs from what it had before. Nothing before the window has settled."""
        if not self.ready:
            return
        data = self._data()
        if data != self._base:
            self.memory.put_data(self.name, data)
            self._base = data

    def _schedule_open(self) -> None:
        QTimer.singleShot(0, self, self._settle)

    def _settle(self) -> None:
        QTimer.singleShot(0, self, self._open)           # a second turn of the event loop: what the first show arranges is not a change

    def _open(self) -> None:
        if self.window.isVisible() and not self.ready:
            self._base = self._data()
            self.ready = True

    def eventFilter(self, obj, ev) -> bool:
        if self.window is not None and obj is self.window:
            kind = ev.type()
            if kind == QEvent.Type.Show:
                self._schedule_open()
            elif kind in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.WindowStateChange):
                if self.ready:
                    self._later.touch()
            elif kind == QEvent.Type.Close:
                self._later.cancel()
                self.save()
            elif kind == QEvent.Type.Hide and not ev.spontaneous():          # a dialog that is accepted or rejected is hidden, not closed
                self._later.cancel()
                self.save()
                self.ready = False
        return False


class SplitterKeeper(QObject):
    """Keeps the sizes of the parts of a splitter that the person drags."""

    splitter = None

    def __init__(self, splitter, memory: UiMemory, name: str, delay_ms: int = SAVE_DELAY_MS):
        super().__init__(splitter)
        self.splitter, self.memory, self.name = splitter, memory, name
        self._later = Autosave(self.save, self, delay_ms)
        self.apply()
        splitter.splitterMoved.connect(self._moved)      # (a drag of a handle; setSizes does not send it)
        splitter.installEventFilter(self)

    def apply(self) -> bool:
        sizes = self.memory.get_data(self.name, kind=list)
        if sizes is None or len(sizes) != self.splitter.count() or not all(type(v) is int and 0 <= v <= MAX_SPLIT for v in sizes) or sum(sizes) <= 0:
            return False
        self.splitter.setSizes(sizes)
        return True

    def save(self) -> None:
        sizes = [int(v) for v in self.splitter.sizes()]
        if sum(sizes) > 0:
            self.memory.put_data(self.name, sizes)

    def flush(self) -> None:
        self._later.flush()

    def _moved(self, *_args) -> None:
        self._later.touch()

    def eventFilter(self, obj, ev) -> bool:
        if self.splitter is not None and obj is self.splitter and ev.type() == QEvent.Type.Hide:           # the window closes
            self.flush()
        return False


class ColumnKeeper(QObject):
    """Keeps the widths of the columns `columns` of a header, as the person drags them (a double click on a border too). Widths that the program sets are not written."""

    header = None

    def __init__(self, header, memory: UiMemory, name: str, columns):
        super().__init__(header)
        self.header, self.memory, self.name, self.columns = header, memory, name, tuple(columns)
        self._before: dict | None = None                 # the widths when the mouse button went down
        header.viewport().installEventFilter(self)
        self.apply()

    def _widths(self) -> dict:
        return {c: self.header.sectionSize(c) for c in self.columns if 0 <= c < self.header.count()}

    def _stored(self) -> dict:
        data = self.memory.get_data(self.name, kind=dict) or {}
        return {k: v for k, v in data.items() if type(v) is int and MIN_COLUMN <= v <= MAX_COLUMN}

    def apply(self) -> None:
        """Give the columns the remembered widths (call again after the program has set widths of its own)."""
        stored = self._stored()
        for c in self._widths():
            if str(c) in stored:
                self.header.resizeSection(c, stored[str(c)])

    def eventFilter(self, obj, ev) -> bool:
        if self.header is None:
            return False
        kind = ev.type()
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            self._before = self._widths()
        elif kind == QEvent.Type.MouseButtonRelease and self._before is not None:
            QTimer.singleShot(0, self, self._released)   # after the header has dealt with it
        return False

    def _released(self) -> None:
        before, self._before = self._before, None
        if before is None:
            return
        changed = {str(c): w for c, w in self._widths().items() if w != before.get(c) and MIN_COLUMN <= w <= MAX_COLUMN}
        if changed:
            self.memory.put_data(self.name, {**self._stored(), **changed})

    def flush(self) -> None:
        """Nothing waits: a width is written when the mouse button is released."""


def keep_window(window: QWidget, memory: UiMemory, name: str, *, place: bool = True, screens_provider=None) -> WindowKeeper:
    return WindowKeeper(window, memory, name, place=place, screens_provider=screens_provider)


def keep_splitter(splitter, memory: UiMemory, name: str) -> SplitterKeeper:
    return SplitterKeeper(splitter, memory, name)


def keep_columns(header, memory: UiMemory, name: str, columns) -> ColumnKeeper:
    return ColumnKeeper(header, memory, name, columns)
