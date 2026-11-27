"""The map panel: the GPS route of the walk, drawn with QPainter and no map tiles at all, so it works offline and tells nobody anything. (The web viewer's rule:
tiles are opt-in; this panel has none, no network code, no QtWebEngine, no QtLocation and no QtPositioning. A test reads the source of this file and of
route_geometry.py for those names and patches the socket functions to fail.)

    panel = MapPanel(controller, thememgr)        # a dock's content; follows controller.positionChanged and seeks controller.seek_time
    panel.load_gpx("route.gpx")                   # reads the file on a worker thread (the existing reader of gazewake), then shows the route
    panel.show_route(rec.route)                   # or a route that data.load(gpx_path=...) already attached

What it shows: the route as a line coloured plain, by speed or by GPS accuracy (48 steps of one blue ramp, both themes), holes of 5 s or more as a dashed grey line, a green
start and a dark end marker, the position now (orange, interpolated between the fixes; grey and "stale" while the playhead is inside a hole or outside the route in time),
an optional accuracy circle, a grid and a scale bar in metres, a legend. A click or drag on the route (within 14 pixels) seeks to the time of the nearest fix; a press far from
the route, a middle or right drag, or Shift and a drag pans; the wheel zooms about the pointer; a double click shows the whole route again; hovering the route shows the time
and the speed. Keys (the map has the focus): + and - zoom, 0 shows the whole route, Ctrl and an arrow pans, Page up and Page down seek to the previous or next fix. (Space,
Left, Right and Home stay the play and step keys of the window.)

The geometry (projection, fit, nearest fix, gaps, colours) is in `route_geometry.py`, free of Qt; this file only paints and listens.
"""
from __future__ import annotations

import bisect
import datetime
import math
import os
import threading

from PySide6.QtCore import QEvent, QLocale, QObject, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontMetrics, QGuiApplication, QKeyEvent, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF, QValidator
from PySide6.QtWidgets import (QButtonGroup, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QStackedWidget, QToolButton,
                               QToolTip, QVBoxLayout, QWidget)

from . import data, icons, theme
from . import route_geometry as rg
from . import tile_math
from .panels import PanelBody
from .scale import format_time
from .ui_memory import UiMemory

__all__ = ["MapView", "MapPanel", "ask_for_gpx", "MODES", "WHEEL_STEP"]

MODES = ("plain", "speed", "accuracy")
MODE_TEXT = {"plain": "Plain", "speed": "Speed", "accuracy": "Accuracy"}
MODE_TIP = {"plain": "One colour for the whole route", "speed": "Colour the route by the walking speed from the phone GPS",
            "accuracy": "Colour the route by the accuracy the phone GPS reported (smaller is better)"}
MODE_UNIT = {"speed": "m/s", "accuracy": "m"}
MODE_TITLE = {"speed": "Speed", "accuracy": "GPS accuracy"}
WHEEL_STEP = 1.25                              # one notch of the wheel zooms by this factor
KEY_ZOOM = 1.4
SCRUB_TOLERANCE_FACTOR = 3.0                   # while a drag is scrubbing, the pointer may stray this much further from the route than a click may
OVERLAP_ADVICE = "Check that the GPS data belong to this recording and that their times are UTC."
REFERENCE_FALLBACK = "This route is shown for reference only: it has fewer than two positions or lies outside the time of the recording."
DEFAULT_HINT = ("The map shows the phone's GPS route of the walk. It needs no internet and sends nothing anywhere. "
                "Choose the GPX file that belongs to this recording.")


def ask_for_gpx(parent=None, folder: str = "") -> str:
    """The GPS file the person picks in a file dialog ("" when the dialog is closed). A separate function so that a test can replace it (a test never opens a dialog)."""
    path, _ = QFileDialog.getOpenFileName(parent, "Open the GPS route of the walk (a GPX file)", folder, "GPS routes (*.gpx);;All files (*)")
    return path


class _Push(QPushButton):
    """A button that keeps Space and Return for itself (the window's Space is play and pause)."""

    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ShortcutOverride and isinstance(ev, QKeyEvent) and ev.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            ev.accept()
            return True
        return super().event(ev)


class _Tool(QToolButton):
    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ShortcutOverride and isinstance(ev, QKeyEvent) and ev.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            ev.accept()
            return True
        return super().event(ev)


class _ShiftSpin(QDoubleSpinBox):
    """The field of the route's clock: seconds, written the short way ('+20', '-1.5', '0'), up to whole milliseconds."""

    def textFromValue(self, value: float) -> str:
        if not value:
            return "0"
        loc = QLocale(self.locale())
        loc.setNumberOptions(QLocale.NumberOption.OmitGroupSeparator)                  # (the field is read back in the person's own locale: a decimal comma stays a comma)
        text = loc.toString(abs(value), "f", 3)
        if loc.decimalPoint() in text:
            text = text.rstrip("0").rstrip(loc.decimalPoint())
        return ("-" if value < 0 else "+") + text

    def _parse(self, text: str) -> float | None:
        """What was typed, read the way a person means it: '.' and ',' are both a decimal point (never a group separator: '7.5' is seven and a half seconds, '1.000' is one
        second even on a PC whose locale writes the decimal comma), more than one of them is not a number. None when it is not (yet) a number."""
        t = text
        for part in (self.prefix(), self.suffix()):
            if part:
                t = t.replace(part, "", 1)
        t = t.strip().replace("\u2212", "-").replace(" ", "")
        if not t or t in ("+", "-") or t.count(",") + t.count(".") > 1:
            return None
        try:
            v = float(t.replace(",", "."))
        except ValueError:
            return None
        return v if math.isfinite(v) else None

    def valueFromText(self, text: str) -> float:
        v = self._parse(text)
        return self.value() if v is None else v

    def fixup(self, text: str) -> str:
        """Something that is not a number goes back to the value that the field holds (Qt's own repair would drop the separators and make '12.5.3' into 1253)."""
        return self.textFromValue(self.value())

    def validate(self, text: str, pos: int):
        v = self._parse(text)
        if v is None or not (self.minimum() <= v <= self.maximum()):
            return (QValidator.State.Intermediate, text, pos)
        return (QValidator.State.Acceptable, text, pos)


def _qcolor(h: str, alpha: float = 1.0) -> QColor:
    c = QColor(h)
    c.setAlphaF(alpha)
    return c


def _utc_text(start_ns: int | None, t_ms: float) -> str:
    """The clock time (UTC) of a time in the recording, '12:03:41', or '' when the start is not known."""
    if start_ns is None:
        return ""
    try:
        return datetime.datetime.fromtimestamp((start_ns + t_ms * 1e6) / 1e9, datetime.timezone.utc).strftime("%H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return ""


# ------------------------------------------------------------------------------------------------------------------------------------------------ the canvas
class MapView(QWidget):
    """The painted route. Knows nothing of the controller: `set_time` moves the marker, `seekRequested(ms)` asks for a seek."""

    seekRequested = Signal(float)                    # the time (ms) of the fix that was clicked, dragged to or reached by a key
    hoverChanged = Signal(int)                       # the fix under the pointer, -1 when none
    viewChanged = Signal()                           # zoomed, panned or fitted
    followChanged = Signal(bool)                     # "keep the position in view" was switched on or off (by the person, or by a drag, a key pan or a fit)
    followDropped = Signal()                         # the person ended the following by taking the map into their own hands (a drag, a key pan, a fit)

    def __init__(self, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.route: rg.RouteData | None = None
        self.clean: rg.CleanRoute | None = None
        self.proj: rg.Projection | None = None
        self.xs = self.ys = None
        self.index: rg.RouteIndex | None = None
        self.view: rg.View | None = None
        self.fit_scale = 1.0
        self.auto_fit = True
        self.mode = "plain"
        self.show_circle = False
        self.show_grid = True
        self.follow = False
        self._follow_waits = False                    # following that came back from the last time: nothing to move while the whole route is shown
        self.marker_shown = False                     # False for a route that is only for reference (one fix, or no overlap in time with the recording): no marker, no seeking
        self.now_ms = 0.0
        self.duration_ms: float | None = None
        self.start_ns: int | None = None
        self.hover = -1
        self.drag: str | None = None
        self.layers_built = 0
        self._layer: QPixmap | None = None
        self._layer_key = None
        self._pan_last = QPointF()
        self._bins: dict = {}
        self._ranges: dict = {}
        self._version = 0
        self.tiles = None                             # the street map's TileLoader while the person has it switched on (map_tiles.py), else None: nothing is asked from the network
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(160, 120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setAccessibleName("Map of the GPS route")
        self.setAccessibleDescription("Click the route to go to that moment. Plus and minus zoom, 0 shows the whole route, Control with an arrow moves the map, "
                                      "Page up and Page down go to the previous or next GPS fix.")
        if thememgr is not None:
            thememgr.changed.connect(self.update)

    def set_tiles(self, loader) -> None:
        """Draw the street map behind the route (`loader`: a map_tiles.TileLoader) or, with None, the plain route again."""
        if loader is self.tiles:
            return
        if self.tiles is not None:
            try:
                self.tiles.tileReady.disconnect(self._on_tile)
            except (RuntimeError, TypeError):
                pass
        self.tiles = loader
        if loader is not None:
            loader.tileReady.connect(self._on_tile)
        self._on_tile()

    def _on_tile(self) -> None:
        self._version += 1                              # a tile arrived (or the map was switched): the picture of the layer is drawn again
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(360, 300)

    # ---- the route
    def set_route(self, route: rg.RouteData | None, duration_ms: float | None = None, start_ns: int | None = None, keep_view: bool = False) -> rg.CleanRoute | None:
        """Show `route` (None clears the map). Returns the clean route (None when no usable fix is left). The view is fitted to the whole route, unless `keep_view` is
        True and the route is the same one in space (only its times changed: a shift of the phone clock): then zoom and place stay, and so does the following."""
        old_proj, old_view = self.proj, self.view
        self.hover, self.drag = -1, None
        self.route = route
        self.duration_ms, self.start_ns = duration_ms, start_ns
        self.clean = rg.clean_route(route.t_ms, route.lat, route.lon, route.speed_ms, route.hacc_m) if route is not None else None
        self._bins, self._ranges = {}, {}
        self._version += 1
        if self.clean is None:
            self.proj = self.xs = self.ys = self.index = self.view = None
            self.marker_shown = False
            self._layer = None
            self.update()
            return None
        self.proj = rg.make_projection(self.clean.lat, self.clean.lon)
        self.xs, self.ys = rg.project_route(self.clean, self.proj)
        self.index = rg.RouteIndex(self.xs, self.ys)
        for mode, col in (("speed", self.clean.speed), ("accuracy", self.clean.hacc)):
            self._ranges[mode] = rg.value_range(col)
        self.marker_shown = self._lies_in_the_recording()
        if keep_view and old_view is not None and old_proj == self.proj:
            self.view, self._layer = old_view, None
        else:
            self.auto_fit = True
            self._fit_now()
        self.update()
        return self.clean

    def _lies_in_the_recording(self) -> bool:
        """True when the route has a place that moves with the clock: two fixes or more, and its time span touches the recording (0 .. duration). Without a duration (a
        view that knows nothing of the recording) every route of two fixes counts."""
        c = self.clean
        if c is None or c.n < 2:
            return False
        return self.duration_ms is None or rg.overlap_state(c.t[0], c.t[c.n - 1], self.duration_ms) == "overlap"

    def available_modes(self) -> tuple:
        """The colourings this route can have: plain always; speed and accuracy when the GPS file holds values for them."""
        return ("plain",) + tuple(m for m in ("speed", "accuracy") if self._ranges.get(m) is not None)

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"unknown colouring {mode!r}; use one of {MODES}")
        if mode not in self.available_modes():
            mode = "plain"
        if mode != self.mode:
            self.mode = mode
            self._layer = None
            self.update()

    def set_option(self, circle: bool | None = None, grid: bool | None = None, follow: bool | None = None) -> None:
        if circle is not None:
            self.show_circle = bool(circle)
        if grid is not None and bool(grid) != self.show_grid:
            self.show_grid = bool(grid)
            self._layer = None
        if follow is not None:
            self._follow_waits = False
            changed = bool(follow) != self.follow
            self.follow = bool(follow)
            if self.follow:
                self._keep_marker_in_view(force=True)
            if changed:
                self.followChanged.emit(self.follow)
        self.update()

    def _stop_following(self) -> None:
        """The person took the map into their own hands (a drag, a key pan, a fit): the position is no longer kept in view, and the check box says so. The web viewer
        does the same at the start of a drag (map.js: dragstart); without it the view is pulled back to the marker at the next tick of the clock."""
        if self.follow:
            self.set_option(follow=False)
            self.followDropped.emit()

    def restore_follow(self) -> None:
        """Follow again, as the person left it the last time. The whole route stays in view (the position is in it) until the map is zoomed: a view that was moved to
        the marker before it has its size would keep a wrong scale."""
        self.follow = True
        self._follow_waits = True
        self.update()

    def recentre(self) -> None:
        """Show the position now in the middle and keep following it (the person asked for it: the "Recentre" action)."""
        self.set_option(follow=True)                                                  # (switching it on puts the marker in the middle, also when it was on already)

    # ---- the view
    def _fit_now(self) -> None:
        if self.clean is None:
            return
        self.view = rg.fit_view(self.xs, self.ys, self.width(), self.height())
        self.fit_scale = self.view.scale
        self._layer = None

    def fit(self) -> None:
        """Show the whole route (and let the panel follow its size again). Asking to see the whole route ends the following: the next tick would pull the view back."""
        self._stop_following()
        self.auto_fit = True
        self._fit_now()
        self.viewChanged.emit()
        self.update()

    def zoom(self, factor: float, px: float | None = None, py: float | None = None) -> bool:
        if self.view is None:
            return False
        px = self.width() / 2.0 if px is None else px
        py = self.height() / 2.0 if py is None else py
        if self.follow and self.marker_shown:                                          # while following, zooming keeps the marker where it is (so a wheel turn never pulls it away)
            mx, my = self.marker_px()
            px, py = mx, my
        changed = self.view.zoom_about(factor, px, py, rg.min_scale_for(self.fit_scale))
        if changed:
            self.auto_fit = False
            self._layer = None
            self.viewChanged.emit()
            self.update()
        return changed

    def pan(self, dx: float, dy: float) -> None:
        """Move the map by (dx, dy) pixels: a drag, or Ctrl and an arrow. It ends the following (see `_stop_following`); a move of nothing does not."""
        if self.view is None or (not dx and not dy):
            return
        self._stop_following()
        self.view.pan_px(dx, dy)
        self.auto_fit = False
        self._layer = None
        self.viewChanged.emit()
        self.update()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        if self.view is None or (self.view.width, self.view.height) == (float(self.width()), float(self.height())):
            return                                                                      # (no route yet, or the size is the one the view has: nothing to redo)
        if self.auto_fit:
            self._fit_now()
        else:
            self.view.width, self.view.height = max(float(self.width()), 1.0), max(float(self.height()), 1.0)
            self._layer = None

    # ---- the time
    def set_time(self, ms: float) -> None:
        """The playhead moved: the marker follows (interpolated between the fixes)."""
        self.now_ms = float(ms)
        if self.follow:
            self._keep_marker_in_view()
        self.update()

    def position_now(self) -> rg.Position | None:
        return rg.position_at(self.clean, self.now_ms) if self.clean is not None else None

    def marker_px(self) -> tuple[float, float]:
        pos = self.position_now()
        return self.view.to_px(*self.proj.project(pos.lat, pos.lon))

    def _keep_marker_in_view(self, force: bool = False) -> None:
        if self.view is None or self.clean is None or not self.marker_shown or (self._follow_waits and self.auto_fit and not force):
            return
        x, y = self.marker_px()
        w, h = self.view.width, self.view.height
        if force or not (0.2 * w <= x <= 0.8 * w and 0.2 * h <= y <= 0.8 * h):
            pos = self.position_now()
            self.view.cx, self.view.cy = self.proj.project(pos.lat, pos.lon)
            self.auto_fit = False
            self._layer = None

    # ---- what is under a point
    def px_of_fix(self, i: int) -> QPointF:
        return QPointF(*self.view.to_px(self.xs[i], self.ys[i]))

    def hit_at(self, pos, factor: float = 1.0) -> rg.Hit | None:
        """The fix nearest to the pointer when the route is within the pick tolerance (14 pixels, times `factor`), else None."""
        if self.view is None:
            return None
        x, y = self.view.to_world(pos.x(), pos.y())
        return self.index.nearest(x, y, rg.PICK_TOLERANCE_PX * factor / self.view.scale)

    def tooltip_for(self, i: int) -> str:
        c = self.clean
        parts = [format_time(c.t[i])]
        clock = _utc_text(self.start_ns, c.t[i])
        if clock:
            parts[0] += f" (UTC {clock})"
        if math.isfinite(c.speed[i]):
            parts.append(rg.format_speed(c.speed[i]))
        if math.isfinite(c.hacc[i]):
            parts.append(f"GPS +/-{c.hacc[i]:.0f} m")
        return "  |  ".join(parts)

    def _seek_to_fix(self, i: int) -> None:
        if self.marker_shown:                                                           # a route that is only for reference has times that mean nothing in this recording
            self.seekRequested.emit(float(self.clean.t[i]))

    # ---- the mouse
    def mousePressEvent(self, ev) -> None:
        if self.view is None:
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        btn, mods, pos = ev.button(), ev.modifiers(), ev.position()
        if btn == Qt.MouseButton.LeftButton and not (mods & Qt.KeyboardModifier.ShiftModifier):
            hit = self.hit_at(pos)
            if hit is not None:
                self.drag = "scrub"
                self._seek_to_fix(hit.index)
            else:                                                                    # far from the route: a click does nothing, a drag moves the map
                self.drag = "pan"
                self._pan_last = pos
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif btn in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton) or (btn == Qt.MouseButton.LeftButton and mods & Qt.KeyboardModifier.ShiftModifier):
            self.drag = "pan"
            self._pan_last = pos
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, ev) -> None:
        if self.view is None:
            return
        pos = ev.position()
        if self.drag == "scrub":
            hit = self.hit_at(pos, SCRUB_TOLERANCE_FACTOR)
            if hit is not None:
                self._seek_to_fix(hit.index)
            self._set_hover(hit.index if hit is not None else -1, ev)
        elif self.drag == "pan":
            d = pos - self._pan_last
            self._pan_last = pos
            self.pan(d.x(), d.y())
        else:
            hit = self.hit_at(pos)
            self._set_hover(hit.index if hit is not None else -1, ev)

    def _set_hover(self, i: int, ev=None) -> None:
        if i != self.hover:
            self.hover = i
            self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0 else Qt.CursorShape.ArrowCursor)
            self.hoverChanged.emit(i)
            self.update()
        if i >= 0 and ev is not None:
            QToolTip.showText(ev.globalPosition().toPoint(), self.tooltip_for(i), self)
        elif ev is not None:
            QToolTip.hideText()

    def mouseReleaseEvent(self, _ev) -> None:
        if self.drag == "pan":
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.drag = None                                                              # (nothing is sought on release: the press and the moves did it)

    def mouseDoubleClickEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton and self.view is not None:
            self.fit()

    def leaveEvent(self, _ev) -> None:
        if self.hover != -1:
            self.hover = -1
            self.hoverChanged.emit(-1)
            self.update()
        QToolTip.hideText()

    def wheelEvent(self, ev) -> None:
        d = ev.angleDelta().y()
        if d and self.view is not None:
            self.zoom(WHEEL_STEP ** (d / 120.0), ev.position().x(), ev.position().y())
        ev.accept()

    # ---- the keys
    _KEYS = (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus, Qt.Key.Key_0, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown)

    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ShortcutOverride and isinstance(ev, QKeyEvent):
            ctrl = bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier)
            if (ev.key() in self._KEYS and not ctrl) or (ctrl and ev.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down)):
                ev.accept()                                                           # these keys belong to the map while it has the focus
                return True
        return super().event(ev)

    def keyPressEvent(self, ev) -> None:
        key, ctrl = ev.key(), bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if self.view is None:
            return super().keyPressEvent(ev)
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal) and not ctrl:
            self.zoom(KEY_ZOOM)
        elif key == Qt.Key.Key_Minus and not ctrl:
            self.zoom(1.0 / KEY_ZOOM)
        elif key == Qt.Key.Key_0 and not ctrl:
            self.fit()
        elif key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            self.seek_neighbour(-1 if key == Qt.Key.Key_PageUp else 1)
        elif ctrl and key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = 0.2 * (self.width() if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) else self.height())
            dx = {Qt.Key.Key_Left: step, Qt.Key.Key_Right: -step}.get(key, 0.0)
            dy = {Qt.Key.Key_Up: step, Qt.Key.Key_Down: -step}.get(key, 0.0)
            self.pan(dx, dy)
        else:
            super().keyPressEvent(ev)

    def seek_neighbour(self, direction: int) -> bool:
        """Ask for the fix before (-1) or after (+1) the playhead. False when there is none (or the route is only for reference)."""
        if self.clean is None or not self.marker_shown:
            return False
        ts, n = self.clean.t, self.clean.n
        if direction > 0:
            i = bisect.bisect_right(ts, self.now_ms + 0.5, 0, n)
            if i >= n:
                return False
        else:
            i = bisect.bisect_left(ts, self.now_ms - 0.5, 0, n) - 1
            if i < 0:
                return False
        self._seek_to_fix(i)
        return True

    def focusInEvent(self, ev) -> None:
        super().focusInEvent(ev)
        self.update()

    def focusOutEvent(self, ev) -> None:
        super().focusOutEvent(ev)
        self.update()

    # ---- painting
    def _dark(self) -> bool:
        return theme.current().dark

    def _mode_bins(self, mode: str):
        if mode == "plain" or self.clean is None:
            return None
        if mode not in self._bins:
            self._bins[mode] = rg.segment_bins(self.clean.speed if mode == "speed" else self.clean.hacc, self.clean.n)
        return self._bins[mode]

    def _font(self, px: int, bold: bool = False) -> QFont:
        f = QFont(self.font())
        f.setPixelSize(px)
        f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
        return f

    def _runs(self):
        t_hi = self.duration_ms if self.duration_ms is not None else math.inf
        return rg.segment_runs(self.clean, self._mode_bins(self.mode), 0.0 if self.duration_ms is not None else -math.inf, t_hi)

    def _layer_key_now(self, dpr: float) -> tuple:
        """Everything the picture of the route depends on: when it changes the layer is drawn again (the pixel ratio counts: the same size on another screen is another picture)."""
        return (self.width(), self.height(), dpr, self.view.cx, self.view.cy, self.view.scale, self.mode, self._dark(), self.show_grid, self._version, self.tiles is not None)

    @staticmethod
    def layer_pixel_size(width: int, height: int, dpr: float) -> tuple[int, int]:
        """The size in device pixels of a picture that covers a widget of width x height logical pixels: rounded UP, so that at 125 % or 150 % the last device column
        and row (which belong to the widget when w x dpr is not a whole number) are in the picture too."""
        return max(1, math.ceil(width * dpr - 1e-9)), max(1, math.ceil(height * dpr - 1e-9))

    def _ensure_layer(self) -> QPixmap:
        dpr = self.devicePixelRatioF()
        key = self._layer_key_now(dpr)
        if self._layer is None or key != self._layer_key:
            pm = QPixmap(*self.layer_pixel_size(self.width(), self.height(), dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(QColor(theme.current().panel))                                     # a new pixmap holds whatever was in memory: every device pixel gets the panel colour first
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self._paint_static(p, theme.current())
            p.end()
            self._layer, self._layer_key = pm, key
            self.layers_built += 1
        return self._layer

    def _paint_static(self, p: QPainter, t: theme.Tokens) -> None:
        P = rg.PALETTE["dark" if t.dark else "light"]
        w, h, v, c = self.width(), self.height(), self.view, self.clean
        p.fillRect(0, 0, w, h, QColor(t.panel))
        if self.tiles is not None and self.proj is not None:
            self._paint_tiles(p, v)
        if self.show_grid and self.tiles is None:                                       # (the grid helps on a plain background; on a street map it only gets in the way)
            self._paint_grid(p, t, v)
        pxs = [0.0] * c.n
        pys = [0.0] * c.n
        for i in range(c.n):
            pxs[i], pys[i] = v.to_px(self.xs[i], self.ys[i])
        p.setBrush(Qt.BrushStyle.NoBrush)
        casing = QPen(_qcolor(P["casing"][0], P["casing"][1]), 9.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(casing)
        for first, last in rg.casing_parts(c):
            self._polyline(p, pxs, pys, first, last)
        runs = self._runs()
        has_gap = has_outside = False
        for run in runs:
            if run.kind == "gap":
                has_gap = True
                pen = QPen(_qcolor(P["gap"], 0.9), 2.0, Qt.PenStyle.CustomDashLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.RoundJoin)
                pen.setDashPattern([3.0, 3.5])
            else:
                has_outside = has_outside or run.outside
                if self.mode == "plain":
                    colour, width = P["faint"] if run.outside else P["route"], 3.0 if run.outside else 5.0
                else:
                    colour, width = rg.bin_colour(t.dark, run.bin), 3.0 if run.outside else 5.0
                pen = QPen(_qcolor(colour, 0.55 if run.outside and self.mode != "plain" else 1.0), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                           Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            self._polyline(p, pxs, pys, run.first, run.last)
        self._paint_ends(p, t, P, pxs, pys)
        self._paint_north(p, t)
        self._paint_scale_bar(p, t)
        self._paint_legend(p, t, P, has_gap, has_outside, pxs, pys)
        if self.tiles is not None:
            self._paint_attribution(p)

    def tile_rect(self, z: int, x: int, y: int, v: rg.View | None = None) -> QRectF:
        """Where tile (x, y) of zoom z lies in the panel: the pixel positions of its north-west and south-east corners through the panel's own projection (the same rule as the route)."""
        v = v or self.view
        (la0, lo0), (la1, lo1) = tile_math.tile_nw(x, y, z), tile_math.tile_nw(x + 1, y + 1, z)
        px0, py0 = v.to_px(*self.proj.project(la0, lo0))
        px1, py1 = v.to_px(*self.proj.project(la1, lo1))
        return QRectF(px0, py0, px1 - px0, py1 - py0)

    def _paint_tiles(self, p: QPainter, v: rg.View) -> None:
        x0, y0, x1, y1 = v.world_rect()
        lat_s, lon_w = self.proj.unproject(x0, y0)
        lat_n, lon_e = self.proj.unproject(x1, y1)
        z = tile_math.zoom_for(v.scale, self.proj.lat0)
        keys = tile_math.visible_tiles(lat_s, lat_n, lon_w, lon_e, z)
        if not keys:
            return
        self.tiles.want(keys)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        for zz, x, y in keys:
            rect = self.tile_rect(zz, x, y, v).adjusted(-0.5, -0.5, 0.5, 0.5)             # (a half pixel more on every side: no hairline between two tiles)
            img = self.tiles.image(zz, x, y)
            if img is not None:
                p.drawImage(rect, img)
                continue
            for up in (1, 2):                                                           # not here yet: the picture of the tile above it (blurry) until it comes
                if zz - up < tile_math.MIN_ZOOM:
                    break
                parent = self.tiles.image(zz - up, x >> up, y >> up)
                if parent is not None:
                    sub = tile_math.TILE_PX / (1 << up)
                    p.drawImage(rect, parent, QRectF((x - ((x >> up) << up)) * sub, (y - ((y >> up) << up)) * sub, sub, sub))
                    break

    def _paint_attribution(self, p: QPainter) -> None:
        """The credit that the tile server asks for, in the bottom right corner (light, because the tiles are light in both themes)."""
        f = self._font(10)
        p.setFont(f)
        text = tile_math.ATTRIBUTION
        fm = QFontMetrics(f)
        w, h = fm.horizontalAdvance(text) + 10, fm.height() + 4
        rect = QRectF(self.width() - w - 4, self.height() - h - 4, w, h)
        p.fillRect(rect, QColor(255, 255, 255, 215))
        p.setPen(QColor("#333333"))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    @staticmethod
    def _polyline(p: QPainter, pxs, pys, first: int, last: int) -> None:
        idx = rg.thin(pxs, pys, first, last)
        if len(idx) == 1:                                                              # a run on one pixel: a dot
            p.drawPoint(QPointF(pxs[idx[0]], pys[idx[0]]))
            return
        p.drawPolyline(QPolygonF([QPointF(pxs[i], pys[i]) for i in idx]))

    def _paint_grid(self, p: QPainter, t: theme.Tokens, v: rg.View) -> None:
        step = rg.grid_step(v.scale)
        if not step > 0:
            return
        x0, y0, x1, y1 = v.world_rect()
        nx, ny = (x1 - x0) / step, (y1 - y0) / step
        if nx > 60 or ny > 60:
            return
        p.setPen(QPen(QColor(t.grid), 1.0))
        k = math.floor(x0 / step)
        while k * step <= x1:
            x = v.to_px(k * step, 0.0)[0]
            p.drawLine(QPointF(x, 0.0), QPointF(x, float(v.height)))
            k += 1
        k = math.floor(y0 / step)
        while k * step <= y1:
            y = v.to_px(0.0, k * step)[1]
            p.drawLine(QPointF(0.0, y), QPointF(float(v.width), y))
            k += 1

    def _label_rect(self, x: float, y: float, text: str, above: bool = True) -> QRectF:
        """Where a small label goes: centred on x, its bottom (above=True) or top (False) at y; kept inside the panel."""
        fm = QFontMetrics(self._font(theme.FONT_PX["caption"], True))
        tw, th = fm.horizontalAdvance(text) + 10, fm.height() + 2
        rx = min(max(x - tw / 2.0, 2.0), max(self.width() - tw - 2.0, 2.0))
        ry = min(max(y - th if above else y, 2.0), max(self.height() - th - 2.0, 2.0))
        return QRectF(rx, ry, tw, th)

    def _end_labels(self, sx: float, sy: float, ex: float, ey: float) -> list:
        """[(text, x, y)] of the labels of the start and the end of the route, from the pixels of the first and the last fix (the one rule of the drawing and of the
        state label that must keep out of their way)."""
        if math.hypot(sx - ex, sy - ey) < 30.0:
            return [("start / end", sx, sy - 12)]
        return [("start", sx, sy - 9), ("end", ex, ey - 12)]

    def end_label_boxes(self) -> list:
        """The rectangles of the start and end labels as they are drawn now."""
        if self.view is None or self.clean is None:
            return []
        n = self.clean.n
        sx, sy = self.px_of_fix(0).x(), self.px_of_fix(0).y()
        ex, ey = self.px_of_fix(n - 1).x(), self.px_of_fix(n - 1).y()
        return [self._label_rect(x, y, text) for text, x, y in self._end_labels(sx, sy, ex, ey)]

    def _label(self, p: QPainter, t: theme.Tokens, x: float, y: float, text: str, above: bool = True) -> None:
        """A small label in a pill on the panel colour (see `_label_rect`)."""
        f = self._font(theme.FONT_PX["caption"], True)
        r = self._label_rect(x, y, text, above)
        p.setPen(QPen(QColor(t.border_strong), 1.0))
        p.setBrush(_qcolor(t.panel, 0.92))
        p.drawRoundedRect(r, 4, 4)
        p.setFont(f)
        p.setPen(QColor(t.text))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_ends(self, p: QPainter, t: theme.Tokens, P: dict, pxs, pys) -> None:
        n = self.clean.n
        sx, sy, ex, ey = pxs[0], pys[0], pxs[n - 1], pys[n - 1]
        p.setPen(QPen(QColor(P["end"]), 3.0))
        p.setBrush(QColor(P["ring"]))
        p.drawEllipse(QPointF(ex, ey), 8.0, 8.0)
        p.setPen(QPen(QColor(P["ring"]), 3.0))
        p.setBrush(QColor(P["start"]))
        p.drawEllipse(QPointF(sx, sy), 5.0, 5.0)
        for text, x, y in self._end_labels(sx, sy, ex, ey):
            self._label(p, t, x, y, text)

    def _paint_north(self, p: QPainter, t: theme.Tokens) -> None:
        x, y = 16.0, 14.0
        p.setPen(QPen(QColor(t.text_dim), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(QPointF(x, y + 18), QPointF(x, y))
        p.drawLine(QPointF(x, y), QPointF(x - 4, y + 6))
        p.drawLine(QPointF(x, y), QPointF(x + 4, y + 6))
        p.setFont(self._font(theme.FONT_PX["caption"], True))
        p.setPen(QColor(t.text_dim))
        p.drawText(QRectF(x + 6, y - 2, 14, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "N")

    def _paint_scale_bar(self, p: QPainter, t: theme.Tokens) -> None:
        metres, px = rg.scale_bar(self.view.scale)
        if metres <= 0 or px < 8:
            return
        x0, y = 12.0, self.height() - 12.0
        p.setPen(QPen(QColor(t.text), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.drawLine(QPointF(x0, y), QPointF(x0 + px, y))
        p.drawLine(QPointF(x0, y - 4), QPointF(x0, y + 1))
        p.drawLine(QPointF(x0 + px, y - 4), QPointF(x0 + px, y + 1))
        p.setFont(self._font(theme.FONT_PX["caption"]))
        p.drawText(QRectF(x0, y - 20, max(px, 60.0), 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, rg.format_length(metres))

    def _paint_legend(self, p: QPainter, t: theme.Tokens, P: dict, has_gap: bool, has_outside: bool, pxs, pys) -> None:
        if self.width() < 230 or self.height() < 170:
            return
        mode = self.mode
        rows = []                                                                      # ("kind", text)
        if mode != "plain":
            rows.append(("title", f"{MODE_TITLE[mode]} ({MODE_UNIT[mode]})"))
            rows.append(("ramp", ""))
        if has_gap:
            rows.append(("gap", "GPS gap (5 s or more)"))
        if has_outside:
            rows.append(("faded", "Outside this recording"))
        if not rows:
            return
        f = self._font(theme.FONT_PX["caption"])
        fm = QFontMetrics(f)
        rng = self._ranges.get(mode) if mode != "plain" else None
        lo_text = hi_text = ""
        if rng is not None:
            lo, hi = rng
            lo_text, hi_text = rg.format_value(lo, lo, hi), rg.format_value(hi, lo, hi)
            if not hi > lo:
                hi_text = ""
                lo_text += " (no change)"
        width = max([fm.horizontalAdvance(text) + 30 for kind, text in rows if kind != "ramp"] + [fm.horizontalAdvance(lo_text) + fm.horizontalAdvance(hi_text) + 40, 110])
        height = 8 + sum(30 if kind == "ramp" else 16 for kind, _ in rows)
        box = QRectF(self.width() - width - 8, 8, width, height)                       # top right, or bottom right when fewer fixes lie under it there
        low = QRectF(self.width() - width - 8, self.height() - height - 8, width, height)

        def under(r: QRectF) -> int:
            r = r.adjusted(-12, -12, 12, 12)
            return sum(1 for x, y in zip(pxs, pys) if r.contains(x, y))
        if under(low) < under(box):
            box = low
        p.setPen(QPen(QColor(t.border), 1.0))
        p.setBrush(_qcolor(t.panel, 0.93))
        p.drawRoundedRect(box, 6, 6)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setFont(f)
        y = box.top() + 5
        for kind, text in rows:
            if kind == "title":
                p.setPen(QColor(t.text))
                p.drawText(QRectF(box.left() + 8, y, width - 12, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
                y += 16
            elif kind == "ramp":
                bar = QRectF(box.left() + 8, y + 2, width - 16, 8)
                grad = QLinearGradient(bar.left(), 0, bar.right(), 0)
                ramp = P["ramp"]
                for k, colour in enumerate(ramp):
                    grad.setColorAt(k / (len(ramp) - 1), QColor(colour))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(grad)
                p.drawRoundedRect(bar, 3, 3)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QColor(t.text_dim))
                p.drawText(QRectF(bar.left(), y + 11, bar.width(), 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lo_text)
                p.drawText(QRectF(bar.left(), y + 11, bar.width(), 14), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, hi_text)
                y += 30
            else:
                if kind == "gap":
                    pen = QPen(_qcolor(P["gap"], 0.9), 2.0, Qt.PenStyle.CustomDashLine)
                    pen.setDashPattern([3.0, 3.5])
                else:
                    pen = QPen(_qcolor(P["faint"] if self.mode == "plain" else P["route"], 0.55), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawLine(QPointF(box.left() + 8, y + 7), QPointF(box.left() + 24, y + 7))
                p.setPen(QColor(t.text_dim))
                p.drawText(QRectF(box.left() + 30, y, width - 34, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
                y += 16

    def paintEvent(self, _ev) -> None:
        t = theme.current()
        p = QPainter(self)
        if self.view is None or self.clean is None:
            p.fillRect(self.rect(), QColor(t.panel))
            p.end()
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(t.panel))                                       # (the widget is opaque: whatever the picture does not reach, e.g. the last device row at 125 %, is this colour)
        p.drawPixmap(0, 0, self._ensure_layer())
        self._paint_dynamic(p, t)
        if self.hasFocus():
            p.setPen(QPen(QColor(t.accent_text), 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        p.end()

    def _paint_dynamic(self, p: QPainter, t: theme.Tokens) -> None:
        P = rg.PALETTE["dark" if t.dark else "light"]
        c, v = self.clean, self.view
        if self.hover >= 0:
            hx, hy = v.to_px(self.xs[self.hover], self.ys[self.hover])
            p.setPen(QPen(QColor(P["hover"]), 2.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(hx, hy), 8.0, 8.0)
        if not self.marker_shown:                                                       # a route that is only for reference has no place now: no marker, no sentence beside it
            return
        pos = rg.position_at(c, self.now_ms)
        x, y = v.to_px(*self.proj.project(pos.lat, pos.lon))
        live = pos.state == "live"
        if self.show_circle:                                                           # the accuracy the phone reported, as a circle on the ground
            acc = self._accuracy_at(pos)
            if acc is not None and acc * v.scale >= 3.0:
                p.setPen(QPen(_qcolor(P["live"] if live else P["stale"], 0.7), 1.5))
                p.setBrush(_qcolor(P["live"] if live else P["stale"], 0.16))
                p.drawEllipse(QPointF(x, y), acc * v.scale, acc * v.scale)
        p.setPen(QPen(QColor(P["ring"]), 3.0 if live else 2.5))
        p.setBrush(QColor(P["live"] if live else P["stale"]))
        r = 8.0 if live else 7.0
        p.drawEllipse(QPointF(x, y), r, r)
        note = self.state_note(pos)
        if note:                                                                        # why the marker is grey: a label next to it
            f = self._font(theme.FONT_PX["caption"])
            fm = QFontMetrics(f)
            box = self.state_note_box(x, y, r, note)
            p.setPen(QPen(QColor(t.border_strong), 1.0))
            p.setBrush(_qcolor(t.panel, 0.95))
            p.drawRoundedRect(box, 5, 5)
            p.setFont(f)
            p.setPen(QColor(t.text))
            p.drawText(box.adjusted(7, 0, -5, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, fm.elidedText(note, Qt.TextElideMode.ElideRight, int(box.width() - 12)))

    def state_note_box(self, x: float, y: float, r: float, note: str) -> QRectF:
        """Where the sentence that says why the marker is grey goes: above the marker, else below it (no room above), and on the side that does not cover the "start" or
        "end" label of the route when the marker sits on one of them (before the first fix and after the last the marker IS the start or the end)."""
        fm = QFontMetrics(self._font(theme.FONT_PX["caption"]))
        width = min(fm.horizontalAdvance(note) + 14, self.width() - 16)
        height = fm.height() + 6
        bx = min(max(x - width / 2.0, 8.0), max(self.width() - width - 8.0, 8.0))
        low = min(y + r + 8.0, max(self.height() - height - 8.0, 8.0))
        above = y - r - 8.0 - height
        places = ([above] if above >= 8.0 else []) + [low]
        keep_clear = [a.adjusted(-3.0, -3.0, 3.0, 3.0) for a in self.end_label_boxes()]
        boxes = [QRectF(bx, by, max(width, 40), height) for by in places]
        return next((b for b in boxes if not any(b.intersects(a) for a in keep_clear)), boxes[0])

    def _accuracy_at(self, pos: rg.Position) -> float | None:
        c = self.clean
        a = c.hacc[pos.i]
        if pos.state == "live" and pos.i + 1 < c.n and math.isfinite(a) and math.isfinite(c.hacc[pos.i + 1]):
            span = c.t[pos.i + 1] - c.t[pos.i]
            f = (self.now_ms - c.t[pos.i]) / span if span > 0 else 0.0
            a = a + min(max(f, 0.0), 1.0) * (c.hacc[pos.i + 1] - a)
        return float(a) if math.isfinite(a) else None

    def state_note(self, pos: rg.Position | None = None) -> str:
        """The sentence that says why the marker is grey ("" while it is live, and "" for a route that is only for reference: it has no marker)."""
        pos = pos or self.position_now()
        if pos is None or pos.state == "live" or not self.marker_shown:
            return ""
        if pos.state == "before":
            return "No GPS yet. Showing the first known position."
        if pos.state == "after":
            return "The GPS record has ended. Showing the last known position."
        return f"No GPS signal for {round(pos.gap_ms / 1000.0)} s. Showing the last known position."


# ------------------------------------------------------------------------------------------------------------------------------------------------ reading a GPX file off the GUI thread
class _GpxWorker(QObject):
    """Runs `data.attach_gpx` on a thread of its own (a day-long GPX file takes seconds) and hands the result back to the GUI thread through a queued signal. A result
    that is no longer wanted (another file was chosen meanwhile) is recognised by its token."""

    done = Signal(int, object)

    def start(self, rec, path: str, token: int) -> None:
        threading.Thread(target=self._run, args=(rec, path, token), name="gazewake-gpx", daemon=True).start()

    def _run(self, rec, path: str, token: int) -> None:
        try:
            result = data.attach_gpx(rec, path)
        except Exception:                                                              # noqa: BLE001 - attach_gpx never raises; this is the last net
            result = data.GpxResult(None, "The GPS file could not be read.")
        try:
            self.done.emit(token, result)
        except RuntimeError:                                                           # the panel went away while the file was read
            pass


# ------------------------------------------------------------------------------------------------------------------------------------------------ the panel
class _EmptyPage(PanelBody):
    """What the map says while there is no route: a plain sentence, the one-line offer of a GPS file found next to the recording, and the button that opens a file."""

    def __init__(self, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SPACING[3], theme.SPACING[3], theme.SPACING[3], theme.SPACING[3])
        lay.setSpacing(theme.SPACING[1])
        lay.addStretch(1)
        self.icon = QLabel()
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.icon)
        self.title = QLabel("No GPS route for this recording")
        self.title.setProperty("role", "title")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title.setWordWrap(True)
        lay.addWidget(self.title)
        self.hint = QLabel(DEFAULT_HINT)
        self.hint.setProperty("role", "dim")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.note = QLabel("")                                                          # why the last file could not be used
        self.note.setProperty("role", "dim")
        self.note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.note.setWordWrap(True)
        self.note.setAccessibleName("Why there is no route")
        lay.addWidget(self.note)
        lay.addSpacing(theme.SPACING[1])
        self.offer = QLabel("")                                                         # "A GPS route file was found next to this recording."
        self.offer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.offer.setWordWrap(True)
        lay.addWidget(self.offer)
        self.use_btn = _Push("")
        self.use_btn.setProperty("primary", True)
        self.use_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        lay.addWidget(self.use_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        self.open_btn = _Push("Open GPS route (GPX)...")
        self.open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_btn.setToolTip("Choose the GPS route file (GPX) of this walk")
        lay.addWidget(self.open_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addStretch(2)
        self.offer.hide()
        self.use_btn.hide()
        self.setMinimumSize(160, 120)
        self._thememgr = thememgr
        self.refresh_icon()
        if thememgr is not None:
            thememgr.changed.connect(self.refresh_icon)

    def refresh_icon(self, *_args) -> None:
        self.icon.setPixmap(icons.render_pixmap("map", 36, colour=theme.current().text_faint, dpr=self.devicePixelRatioF()))

    def set_offer(self, path: str | None) -> None:
        name = os.path.basename(path) if path else ""
        self.offer.setVisible(bool(name))
        self.use_btn.setVisible(bool(name))
        if name:
            self.offer.setText("A GPS route file was found in the gps folder next to this recording.")
            fm = QFontMetrics(self.use_btn.font())
            self.use_btn.setText(f"Use {fm.elidedText(name, Qt.TextElideMode.ElideMiddle, 250)}?")
            self.use_btn.setToolTip(f"Use {name} as the GPS route of this walk. The file is read only when you click.")
            self.use_btn.setAccessibleName(f"Use the GPS route file {name}")


class MapPanel(PanelBody):
    """The dock's content: a toolbar (colouring, fit, options), the canvas or the empty page, and the one-line status."""

    message = Signal(str)                             # a plain sentence for the window's status bar
    choiceMade = Signal(str, object)                  # the person chose: "mode" (a colouring), "follow", "circle" or "grid" (True or False)
    routeChanged = Signal()                           # a route was shown or cleared
    finished = Signal()                               # the GPS file that was being read has been dealt with (route shown or sentence given)

    def __init__(self, controller, thememgr=None, parent: QWidget | None = None, settings=None):
        super().__init__(parent)
        self.ctl = controller
        self.rec = controller.rec
        self.settings = settings                                                        # (optional) remembers whether the street map is on: map_tiles_on() / set_map_tiles_on(bool)
        self._tile_loader = None                                                        # made when the street map is first switched on: nothing touches the network before
        self._tile_problem = ""
        self.suggestion: str | None = None
        self.memory = UiMemory()                                                        # where the folder of the file chooser is kept (the window gives its own)
        self._wanted: dict = {}                                                         # "mode" and "follow" as the person last chose them, for routes that come
        self._busy = False
        self._token = 0
        self._tried: set[str] = set()                                                   # the files that were read already: never offered again
        self._worker = _GpxWorker(self)
        self._worker.done.connect(self._on_worker_done)
        s = theme.SPACING
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        bar = PanelBody()
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(s[1], s[1], s[1], s[1])
        bl.setSpacing(s[1])
        seg = QFrame()
        seg.setObjectName("Segmented")
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(3, 3, 3, 3)
        sl.setSpacing(2)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_buttons: dict[str, QToolButton] = {}
        for mode in MODES:
            b = _Tool()
            b.setText(MODE_TEXT[mode])
            b.setCheckable(True)
            b.setChecked(mode == "plain")
            b.setProperty("chip", True)
            b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(MODE_TIP[mode])
            b.clicked.connect(lambda _c=False, m=mode: self._choose_mode(m))
            self.mode_group.addButton(b)
            self.mode_buttons[mode] = b
            sl.addWidget(b)
        bl.addWidget(seg)
        bl.addStretch(1)
        self.act_follow = QAction("Follow", self)                                        # one action: the chip in this bar and the entry of the menu are the same switch
        self.act_follow.setCheckable(True)
        self.act_follow.setToolTip("Keep the position of the walk in view while the video plays. Dragging the map, panning it with the keys or showing the whole route switches it off.")
        self.follow_btn = _Tool()
        self.follow_btn.setDefaultAction(self.act_follow)
        self.follow_btn.setProperty("chip", True)
        self.follow_btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.follow_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.act_tiles = QAction("Street map", self)                                      # OpenStreetMap behind the route: OFF until the person switches it on (map_tiles.py)
        self.act_tiles.setCheckable(True)
        self.act_tiles.setToolTip("Show a street map (OpenStreetMap) behind the route, to see where the walk was. It loads the map pictures from openstreetmap.org: it needs the internet "
                                  "and tells OpenStreetMap which area you look at (not your recording). Credit: " + tile_math.ATTRIBUTION + ", " + tile_math.COPYRIGHT_URL)
        self.tiles_btn = _Tool()
        self.tiles_btn.setDefaultAction(self.act_tiles)
        self.tiles_btn.setProperty("chip", True)
        self.tiles_btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.tiles_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fit_btn = _Tool()
        self.fit_btn.setText("Fit")
        self.fit_btn.setProperty("flat", True)
        self.fit_btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.fit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fit_btn.setToolTip("Show the whole route (0, or a double click on the map)")
        bl.addWidget(self.fit_btn)
        self.more_btn = _Tool()
        self.more_btn.setText("More")
        self.more_btn.setProperty("flat", True)
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more_btn.setToolTip("More choices for the map")
        self.menu = QMenu(self.more_btn)
        self.menu.addAction(self.act_tiles)
        self.menu.addAction(self.act_follow)
        self.act_recentre = self.menu.addAction("Recentre on the position")
        self.act_recentre.setToolTip("Show the position of the walk in the middle and keep following it")
        self.act_circle = self.menu.addAction("Show the GPS accuracy circle")
        self.act_circle.setCheckable(True)
        self.act_grid = self.menu.addAction("Show the grid")
        self.act_grid.setCheckable(True)
        self.act_grid.setChecked(True)
        self.menu.addSeparator()
        self.act_open = self.menu.addAction("Open another GPS route (GPX)...")
        self.more_btn.setMenu(self.menu)
        outer.addWidget(bar)
        self.bar = bar

        self.stack = QStackedWidget()
        self.view = MapView(thememgr)
        self.empty = _EmptyPage(thememgr)
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.empty)
        outer.addWidget(self.stack, 1)

        foot = PanelBody()                                                               # the status line, and under it the chips (street map, follow) and the menu of more choices
        fl = QVBoxLayout(foot)
        fl.setContentsMargins(0, 0, 0, s[1])
        fl.setSpacing(0)
        self.status = QLabel("")
        self.status.setProperty("role", "caption")
        self.status.setWordWrap(True)
        self.status.setContentsMargins(s[1], s[0], s[1], s[0])
        self.status.setAccessibleName("Map status")
        fl.addWidget(self.status)
        chips = QHBoxLayout()
        chips.setContentsMargins(s[1], 0, s[1], 0)
        chips.setSpacing(s[1])
        chips.addStretch(1)
        chips.addWidget(self.tiles_btn)
        chips.addWidget(self.follow_btn)
        chips.addWidget(self.more_btn)
        fl.addLayout(chips)
        outer.addWidget(foot)
        self.foot = foot

        self.shift_row = PanelBody()                                                      # the clock of the phone: where the route sits on the timeline
        sr = QHBoxLayout(self.shift_row)
        sr.setContentsMargins(s[1], 0, s[1], s[1])
        sr.setSpacing(s[1])
        shift_tip = ("Moves the route later (+) or earlier (-) on the timeline by this many seconds, with its speed signal. Use it when the clock of the phone was wrong. "
                     "The shift is saved with the recording, and the Alignment tab of the browser viewer shows the same shift. The video and the eye tracker are never moved.")
        self.shift_spin = _ShiftSpin()
        self.shift_spin.setRange(-data.MAX_ROUTE_SHIFT_S, data.MAX_ROUTE_SHIFT_S)
        self.shift_spin.setDecimals(3)
        self.shift_spin.setSingleStep(1.0)
        self.shift_spin.setPrefix("Route shift ")
        self.shift_spin.setSuffix(" s")
        self.shift_spin.setMinimumWidth(110)
        self.shift_spin.setKeyboardTracking(False)
        self.shift_spin.setAccessibleName("Route shift in seconds")
        self.shift_spin.setAccessibleDescription(shift_tip)
        self.shift_spin.setToolTip(shift_tip)
        self.shift_apply = _Tool()
        self.shift_apply.setText("Apply")
        self.shift_apply.setToolTip("Save this shift and move the route")
        self.shift_reset = _Tool()
        self.shift_reset.setText("Reset")
        self.shift_reset.setToolTip("Take the shift away (the route goes back to the times of the GPS file)")
        for b in (self.shift_apply, self.shift_reset):
            b.setProperty("flat", True)
            b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        sr.addWidget(self.shift_spin, 1)
        sr.addWidget(self.shift_apply)
        sr.addWidget(self.shift_reset)
        outer.addWidget(self.shift_row)
        self._shift_shown = 0.0                                                           # the shift the field was last set to from the recording

        self.shift_apply.clicked.connect(lambda _c=False: self.apply_field())
        self.shift_reset.clicked.connect(lambda _c=False: self.set_shift(0.0))
        self.shift_spin.lineEdit().returnPressed.connect(self.apply_field)
        self.act_recentre.triggered.connect(lambda _c=False: self._recentre_chosen())
        self.view.followChanged.connect(self._on_follow_changed)
        self.view.followDropped.connect(lambda: self._chose("follow", False))
        app = QGuiApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self._on_app_state)
        self.fit_btn.clicked.connect(self.view.fit)
        self.act_follow.toggled.connect(lambda on: self.view.set_option(follow=on))
        self.act_tiles.toggled.connect(self.set_tiles)
        self.act_circle.toggled.connect(lambda on: self.view.set_option(circle=on))
        self.act_grid.toggled.connect(lambda on: self.view.set_option(grid=on))
        for name, action in (("follow", self.act_follow), ("circle", self.act_circle), ("grid", self.act_grid)):
            action.triggered.connect(lambda _c=False, n=name, a=action: self._chose(n, a.isChecked()))    # (`triggered`: the person, never the program)
        self.act_open.triggered.connect(lambda _c=False: self.choose_and_load())
        self.empty.open_btn.clicked.connect(lambda _c=False: self.choose_and_load())
        self.empty.use_btn.clicked.connect(lambda _c=False: self.accept_suggestion())
        self.view.seekRequested.connect(self.ctl.seek_time)
        controller.positionChanged.connect(self._on_position)
        self.view.hoverChanged.connect(self._on_hover)
        self.setMinimumSize(160, 120)
        self.show_route(self.rec.route, self.rec.route_note)
        self.view.set_time(controller.playhead_ms)
        if settings is not None and settings.map_tiles_on():                                # the person switched the street map on before: it stays on
            self.act_tiles.setChecked(True)

    # ---- the route
    def show_route(self, route: rg.RouteData | None, note: str = "", keep_view: bool = False) -> bool:
        """Show a route that is already in memory (the recording's own, or the result of a read). `note`: with a route, the sentence that says why it is only for reference
        ("" for an ordinary route); without one, why there is none. `keep_view`: the route is the same one in space (a new clock): zoom and place stay. False when it has
        no usable fix: the empty page then says why."""
        clean = self.view.set_route(route, self.rec.duration_ms, self.rec.start_ns, keep_view)
        if clean is None:
            route = None
        self.rec.route = route if clean is not None else None
        self._reference = ""
        if route is None:
            if self.rec.path and not self._busy:
                offered = rg.find_sibling_gpx(self.rec.path)                            # (a listing of two folders: the file itself is not opened)
                self.suggestion = offered if offered and self._key(offered) not in self._tried else None
            self.empty.note.setText(note or self.rec.route_note)
            self.empty.note.setVisible(bool(self.empty.note.text()))
            self.empty.set_offer(self.suggestion)
            self.stack.setCurrentWidget(self.empty)
            self.status.setText("")
        else:
            self.suggestion = None
            self.empty.set_offer(None)
            self.stack.setCurrentWidget(self.view)
            if not self.view.marker_shown:                                                # for reference only: the person is told why, and where to set the clock right
                self._reference = note or REFERENCE_FALLBACK
            self.status.setText(self._status_text())
            self.status.setToolTip("\n".join(self._route_notes()))
        modes = self.view.available_modes()
        self.bar.setVisible(route is not None)                                           # the colouring and the view buttons mean something only with a route
        self.foot.setVisible(route is not None)
        self.shift_row.setVisible(route is not None)
        for mode, b in self.mode_buttons.items():
            b.setVisible(mode in modes)                                                  # a GPS file without speed values has no Speed colouring
        if self.view.mode not in modes:
            self.view.set_mode("plain")
        self.mode_buttons[self.view.mode].setChecked(True)
        for w in (self.fit_btn, self.act_grid):
            w.setEnabled(route is not None)
        for w in (self.act_circle, self.act_follow, self.act_recentre):                  # (a route that is only for reference has no position now to follow or to circle)
            w.setEnabled(route is not None and self.view.marker_shown)
        if not self.view.marker_shown and self.act_follow.isChecked():
            self.act_follow.setChecked(False)                                            # (nothing to follow: the chip does not stay on)
        self._apply_wanted()
        if route is not None:
            self._set_shift_field(data.route_shift_s(self.rec))
        self.routeChanged.emit()
        return route is not None

    # ---- the person's choices (the window keeps them: viewer_memory.py)
    def restore_choices(self, mode: str | None = None, follow: bool | None = None, circle: bool | None = None, grid: bool | None = None) -> None:
        """The choices of the last time; None leaves a choice as it is. A colouring or a following that this route cannot have waits for one that can."""
        if circle is not None:
            self.act_circle.setChecked(circle)
        if grid is not None:
            self.act_grid.setChecked(grid)
        if mode is not None:
            self._wanted["mode"] = mode
        if follow is not None:
            self._wanted["follow"] = follow
        self._apply_wanted()

    def _apply_wanted(self) -> None:
        """Colour and follow the route that is shown as the person chose, as far as it can be."""
        if self.view.clean is None:
            return
        mode = self._wanted.get("mode")
        if mode in self.view.available_modes():
            self.set_mode(mode)
        if self._wanted.get("follow") and self.view.marker_shown and not self.act_follow.isChecked():
            self.act_follow.blockSignals(True)                                           # (not as a click does it: the view takes it up when it is ready)
            self.act_follow.setChecked(True)
            self.act_follow.blockSignals(False)
            self.view.restore_follow()

    def _chose(self, name: str, value) -> None:
        if name in ("mode", "follow"):
            self._wanted[name] = value
        self.choiceMade.emit(name, value)

    def _choose_mode(self, mode: str) -> None:
        self.set_mode(mode)
        self._chose("mode", self.view.mode)

    def _recentre_chosen(self) -> None:
        self.view.recentre()
        self._chose("follow", self.view.follow)

    def set_tiles(self, on: bool) -> None:
        """Switch the street map on or off (and remember it). Switched off, the program asks nothing from the network and the plain route is drawn."""
        on = bool(on)
        if self.act_tiles.isChecked() != on:
            self.act_tiles.setChecked(on)                                               # (the toggled signal comes back here)
            return
        if on:
            from . import map_tiles                                                      # (only now: the part of the program that uses the network)
            if self._tile_loader is None:
                self._tile_loader = map_tiles.TileLoader(self)
                self._tile_loader.problem.connect(self._on_tile_problem)
            self._tile_problem = ""
            self.view.set_tiles(self._tile_loader)
        else:
            self.view.set_tiles(None)
            if self._tile_loader is not None:
                self._tile_loader.close()
                self._tile_loader.deleteLater()
                self._tile_loader = None
            self._tile_problem = ""
        if self.settings is not None and self.settings.map_tiles_on() != on:      # (a switch that comes back at the start writes nothing)
            self.settings.set_map_tiles_on(on)
        self._refresh_status()

    def _on_tile_problem(self, text: str) -> None:
        self._tile_problem = text
        self._refresh_status()

    def _refresh_status(self) -> None:
        if self.view.clean is not None and not self._busy:
            self.status.setText(self._status_text())

    def _status_text(self, extra: str = "") -> str:
        """The one line under the map: what the route is, why it is only for reference (when it is), and `extra` (what the last file or the last shift said)."""
        clean = self.view.clean
        if self._reference:                                                             # (a route that is only for reference is not "assumed right": the sentence says what it is)
            text = self._reference
        else:
            text = rg.status_text(clean)
            if clean.dropped:
                text += f". {clean.dropped} fix{'es' if clean.dropped != 1 else ''} without a usable position left out"
        if extra:
            text = text.rstrip(".") + ". " + extra
        if self._tile_problem:
            text = text.rstrip(".") + ". " + self._tile_problem
        elif self.view.tiles is not None:
            text = text.rstrip(".") + ". " + tile_math.PRIVACY_TEXT
        return text

    def _route_notes(self) -> list:
        """The sentences about the GPS file that the tool tip of the status line carries: the session's own (the shift sentences follow the shifts as they are now), without
        the one about "no overlap" that was worked out for the file's own times and may be out of date after a shift."""
        notes = self.rec.session.notes if self.rec.session is not None else self.rec.notes
        out = [n for n in notes if "GPS" in n and not n.startswith(data.NO_OVERLAP_PREFIX)]
        if self._reference:
            out.append(self._reference + (" " + OVERLAP_ADVICE if self._reference.startswith(data.NO_OVERLAP_PREFIX) else ""))
        return out

    def _sync_speed_track(self, track_data) -> None:
        """The speed signal of the phone in the controller (and so in the signals list and the timeline): the new one replaces the old, none removes it."""
        if track_data is None:
            self.ctl.remove_track(data.ROUTE_SPEED_ID)
        else:
            self.ctl.set_track(track_data)

    # ---- the clock of the route
    def _set_shift_field(self, seconds: float) -> None:
        self._shift_shown = float(seconds)
        self.shift_spin.setValue(float(seconds))
        self.shift_reset.setEnabled(float(seconds) != 0.0 and not self._busy)

    def apply_field(self) -> bool:
        """The number in the field (what was typed is taken first) is the shift: the Apply button and the Return key."""
        self.shift_spin.interpretText()
        return self.set_shift(self.shift_spin.value())

    def set_shift(self, seconds: float) -> bool:
        """Set the shift of the route's clock (see `data.set_route_shift`: seconds, + later, saved in the viewer's own file), move the route, the marker and the speed
        signal at once, and say what happened. False when it could not be done (the sentence says why)."""
        if self._busy or self.rec.route is None:
            return False
        state = data.set_route_shift(self.rec, seconds)
        self._show_state(state)
        self.message.emit(state.message)
        if not state.ok and self.view.clean is not None:
            self.status.setText(self._status_text(state.message))
        return state.ok

    def refresh_shift(self) -> bool:
        """Look at the saved shifts again (the browser viewer may have changed them since): when the route's clock is another one, the route follows. True when it moved."""
        if self._busy or self.rec.route is None or not data.follow_saved_shift(self.rec):
            return False
        state = data.route_state(self.rec)
        if state.route is None:
            return False
        data.adopt_route_state(self.rec, state)
        self._show_state(state)
        self.message.emit(f"The route shift was changed elsewhere: it is now {data.signed_seconds(state.shift_s)}.")
        return True

    def _show_state(self, state) -> None:
        """Show what `data.route_state` found: the route with its new times (the view stays where it is), its sentence and its speed signal."""
        if state.route is None:
            return
        self.show_route(state.route, state.sentence, keep_view=True)
        self._sync_speed_track(state.track_data)
        self.view.set_time(self.ctl.playhead_ms)

    def _on_app_state(self, state) -> None:
        if state == Qt.ApplicationState.ApplicationActive:
            self.refresh_shift()

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        self.refresh_shift()

    def _on_follow_changed(self, on: bool) -> None:
        if self.act_follow.isChecked() != on:
            self.act_follow.setChecked(on)                                                # (a drag or a key pan switched it off: the chip and the menu entry say so)

    def set_mode(self, mode: str) -> None:
        self.view.set_mode(mode)
        self.mode_buttons[self.view.mode].setChecked(True)

    # ---- opening a file
    @staticmethod
    def _key(path) -> str:
        return os.path.normcase(os.path.abspath(str(path)))

    @property
    def busy(self) -> bool:
        return self._busy

    def load_gpx(self, path) -> bool:
        """Read a GPS route file (GPX) for this recording and show it. The file is read on a worker thread; the answer comes back through `finished` (and `message`).
        False when a file is being read already."""
        if self._busy:
            return False
        self._busy = True
        self._token += 1
        self._tried.add(self._key(path))
        self._set_reading(True, os.path.basename(str(path)))
        self._worker.start(self.rec, str(path), self._token)
        return True

    def _set_reading(self, on: bool, name: str = "") -> None:
        for b in (self.empty.open_btn, self.empty.use_btn, self.act_open):
            b.setEnabled(not on)
        self.shift_row.setEnabled(not on)                                               # the route is about to be replaced: its clock is not touched meanwhile
        if on:
            text = f"Reading the GPS file {name} ..."
            if self.rec.route is None:                                                  # the empty page is what is on show: it says it
                self.empty.note.setText(text)
                self.empty.note.setVisible(True)
            else:
                self.status.setText(text)

    def _on_worker_done(self, token: int, result) -> None:
        if token != self._token:
            return
        self._busy = False
        self._set_reading(False)
        data.adopt_gpx(self.rec, result)
        if result.route is not None:
            self.show_route(result.route, result.sentence)
            self._sync_speed_track(result.track_data)
            self.message.emit(f"GPS route read: {result.route.n:,} fixes." + (f" {result.sentence}" if result.sentence else ""))
        else:
            sentence = result.sentence or "The GPS file could not be used."
            if self.rec.route is None:
                self.show_route(None, self.rec.route_note)                              # no route at all: the page says why
            else:                                                                       # the route that was there stays as it is (zoom and all); the status line says what happened
                self.status.setText(self._status_text(sentence))
                self._set_reading(False)
            self.message.emit(sentence)
        self.view.set_time(self.ctl.playhead_ms)
        self.finished.emit()

    def choose_and_load(self) -> bool:
        """Ask for a GPS file and read it ("" from the dialog: nothing happens). The dialog starts in the folder where it was used last, else next to the
        recording."""
        folder = os.path.dirname(self.suggestion) if self.suggestion else (os.path.dirname(self.rec.path) if self.rec.path else "")
        path = ask_for_gpx(self, self.memory.folder("gpx", folder))
        if not path:
            return False
        self.memory.remember_folder("gpx", path)
        return self.load_gpx(path)

    def accept_suggestion(self) -> bool:
        """The person said yes to the offered file: read it now (never before)."""
        return self.load_gpx(self.suggestion) if self.suggestion else False

    # ---- the clock
    def _on_position(self, ms: float, _index: int) -> None:
        self.view.set_time(ms)

    def _on_hover(self, i: int) -> None:
        pass
