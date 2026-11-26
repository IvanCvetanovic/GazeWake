"""The pictures of the "Compare values" window (study_compare.py), drawn with QPainter. They show how two measurements went together in the walks of a study.
They only draw what they are given and report what was picked: the numbers come from study_stats.

    grid = ScatterGrid(thememgr)                             one small picture for each participant, all with the same two axes
    grid.set_data(panels, x, y, clock, lag_min)              pointClicked(pid, minute_s)
    cloud = TogetherScatter(thememgr)                        every participant in one picture, one of them highlighted
    cloud.set_data(points, x, y, clock, lag_min)             pointClicked(pid, minute_s); set_highlight(pid or None)
    matrix = MatrixView(thememgr)                            the overview: a square of the measurements, one coloured cell for each pair
    matrix.set_data(variables, summaries, lag_min)           cellClicked(first column, second column)
    lines = LinesView(thememgr)                              one participant over time: the first value above, the second one below
    lines.set_data(pid, minutes, a, b, clock, mark_outside)  minuteClicked(pid, minute_s)

RULES  One y axis in each picture; thin solid grid lines; axis titles with their units; every word in a text colour of the theme (on a coloured cell black or
       white), never in the colour of the data. The mouse picks the nearest point within 12 pixels and shows it in a tool tip; the arrow keys move a marker
       through the same things and Enter or Space picks the marked one. A faded picture (`set_dimmed`) ignores clicks and keys.

Every picture has a `canvas`, the widget that draws (the grid and the matrix scroll it when it is larger than the room; the other two are their own canvas).
Where things are can be asked without painting (`point_pos`, `hit`, `cell_rect`, `label_boxes` ...), in the coordinates of the canvas.
Times are whole seconds since 1970 UTC and are written as the local clock of the study (study_timeline.LocalClock).
"""
from __future__ import annotations

import html
import math
from bisect import bisect_left
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QFrame, QScrollArea, QStyle, QToolTip, QWidget

from . import theme
from .study_stats import MIN_MINUTES
from .study_timeline import LocalClock, tick_step, tick_times

__all__ = ["Variable", "Panel", "ScatterGrid", "TogetherScatter", "MatrixView", "LinesView", "rho_text", "number_text", "value_text", "no_number_words",
           "minutes_words", "people_words", "lag_words", "nice_ticks", "value_range", "wrap_lines", "cell_fill", "ink_on", "tool_tip", "HIT_PX", "DOT_R",
           "POLES", "DASH", "TOO_FEW", "NEVER_CHANGED", "SHARED_TIP"]

HIT_PX = 12                                            # the pointer picks the nearest point within this many pixels
DOT_R = 4.0                                            # the radius of a dot
FADED = 0.35                                           # how strongly a dimmed picture is drawn
_Y_EACH = 28                                           # about one label of an upward axis every this many pixels
MIN_PICTURE_H = 150                                    # a picture is never lower: the window's rows all fit its smallest size
TOO_FEW = "too few minutes"
NEVER_CHANGED = "a value never changed"
SHARED_TIP = "People of one day have the same air sensor and weather values."
DASH = "\u2013"                                        # in a cell without a number
UP, RIGHT = "\u2191", "\u2192"
# the colours of the overview: -1, 0 and +1 on a light and on a dark background
POLES = {False: ("#257de0", "#efefef", "#ec4647"), True: ("#338ced", "#383838", "#eb6263")}
_NAVIGATION = (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Home, Qt.Key.Key_End, Qt.Key.Key_PageUp,
               Qt.Key.Key_PageDown)
_PICKING = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)


# ------------------------------------------------------------------------------------------------------------------ words and numbers
@dataclass(frozen=True)
class Variable:
    """One measurement as the screen names it."""
    column: str
    label: str
    unit: str = ""
    description: str = ""

    @property
    def title(self) -> str:
        return f"{self.label} ({self.unit})" if self.unit else self.label


def rho_text(rho) -> str:
    """"+0.41", "-1.00", "0.00" (never "-0.00")."""
    if rho is None:
        return DASH
    value = round(float(rho), 2)
    return "0.00" if value == 0 else f"{value:+.2f}"


def number_text(value) -> str:
    """A measured value for the screen: no more digits than help (the files keep every digit)."""
    if value is None:
        return "no value"
    value = float(value)
    if not math.isfinite(value):
        return "no value"
    size = abs(value)
    if size >= 1e9:
        return f"{value:.4g}"
    if size >= 100:
        text = f"{value:.1f}"
    elif size >= 1:
        text = f"{value:.2f}"
    else:
        text = f"{value:.3g}"
    if "." in text and "e" not in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def value_text(variable: Variable, value) -> str:
    if value is None:
        return "no value"
    return f"{number_text(value)} {variable.unit}".rstrip()


def no_number_words(pairs: int) -> str:
    """Why a person with this many minutes has no number."""
    return TOO_FEW if pairs < MIN_MINUTES else NEVER_CHANGED


def minutes_words(n: int) -> str:
    return f"{n} minute" if n == 1 else f"{n} minutes"


def people_words(n: int) -> str:
    return f"{n} person" if n == 1 else f"{n} people"


def lag_words(lag_min: int) -> str:
    """"5 minutes later", "1 minute earlier", "" for none."""
    return f"{minutes_words(abs(lag_min))} {'later' if lag_min > 0 else 'earlier'}" if lag_min else ""


def tool_tip(lines) -> str:
    """A tool tip that is shown as the plain text it is."""
    return "<qt>" + "<br>".join(html.escape(str(line)) for line in lines) + "</qt>"


def nice_ticks(lo: float, hi: float, count: int) -> list:
    """[(value, label), ...]: about `count` round values from lo to hi (steps of 1, 2 or 5 times a power of ten)."""
    span = hi - lo
    if not (math.isfinite(span) and span > 0):
        return [(lo, number_text(lo))]
    raw = span / max(1, count)
    power = 10.0 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 5, 10) if m * power >= raw * (1 - 1e-9))
    decimals = max(0, -math.floor(math.log10(step) + 1e-9))
    out: list = []
    index = math.ceil(lo / step - 1e-9)
    while index * step <= hi + step * 1e-9 and len(out) < 60:
        value = index * step
        if max(abs(lo), abs(hi)) >= 1e9 or decimals > 9:
            label = f"{value:.6g}"
        else:
            label = f"{value:.{decimals}f}"
            if float(label) == 0:
                label = label.lstrip("-")
        out.append((value, label))
        index += 1
    return out


def value_range(values) -> tuple:
    """(low, high) of an axis that holds all of the values, with a little room at both ends; never empty."""
    values = [float(v) for v in values]
    if not values:
        return 0.0, 1.0
    lo, hi = min(values), max(values)
    if hi - lo <= max(abs(lo), abs(hi)) * 1e-12:
        pad = abs(lo) * 0.05 or 1.0
    else:
        pad = (hi - lo) * 0.06
    return lo - pad, hi + pad


def _greedy(fm: QFontMetrics, text: str, width: float) -> list:
    lines: list = []
    current = ""
    for word in text.split():
        longer = f"{current} {word}" if current else word
        if current and fm.horizontalAdvance(longer) > width:
            lines.append(current)
            current = word
        else:
            current = longer
    return lines + [current] if current else lines or [""]


def wrap_lines(fm: QFontMetrics, text: str, width: float, max_lines: int = 2) -> list:
    """The words of `text` in at most `max_lines` lines of at most `width` pixels; what does not fit is cut with an ellipsis."""
    lines = _greedy(fm, text, width)
    if len(lines) > max_lines:
        lines = lines[:max_lines - 1] + [" ".join(lines[max_lines - 1:])]
    return [fm.elidedText(line, Qt.TextElideMode.ElideRight, int(width)) for line in lines]


def _fits(fm: QFontMetrics, text: str, width: float, max_lines: int) -> bool:
    lines = _greedy(fm, text, width)
    return len(lines) <= max_lines and all(fm.horizontalAdvance(line) <= width for line in lines)


def cell_fill(rho: float, tokens: theme.Tokens) -> str:
    """The colour of a cell: blue for -1 over neutral grey for 0 to red for +1."""
    low, middle, high = POLES[tokens.dark]
    return theme.mix(middle, high if rho > 0 else low, min(1.0, abs(rho)))


def ink_on(fill: str) -> str:
    """Black or white, whichever is read more easily on this colour."""
    return "#000000" if theme.contrast_ratio("#000000", fill) >= theme.contrast_ratio("#ffffff", fill) else "#ffffff"


def _font(base: QFont, px: int, bold: bool = False) -> QFont:
    f = QFont(base)
    f.setPixelSize(px)
    f.setBold(bold)
    return f


def _quiet(tokens: theme.Tokens) -> str:
    """The grey of what stands back: the other participants, minutes that are not used."""
    return theme.mix(tokens.panel, tokens.text, 0.42)


def _dot(p: QPainter, at: QPointF, colour: str, ring: str, radius: float = DOT_R, ring_w: float = 1.2) -> None:
    p.setPen(QPen(QColor(ring), ring_w))
    p.setBrush(QColor(colour))
    p.drawEllipse(at, radius + ring_w / 2.0, radius + ring_w / 2.0)


def _marked(p: QPainter, at: QPointF, tokens: theme.Tokens) -> None:
    """The ring round the point that the mouse or the keys point at."""
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(tokens.text), 2.0))
    p.drawEllipse(at, DOT_R + 3.5, DOT_R + 3.5)


def _elided(p: QPainter, box: QRectF, flags, text: str) -> None:
    p.drawText(box, flags, QFontMetrics(p.font()).elidedText(text, Qt.TextElideMode.ElideRight, int(box.width())))


class _Scale:
    """Values lo .. hi onto the pixels a .. b."""

    def __init__(self, span: tuple, a: float, b: float):
        self.lo, self.hi, self.a, self.b = span[0], span[1], a, b

    def pos(self, value: float) -> float:
        width = self.hi - self.lo
        return self.a + (value - self.lo) / width * (self.b - self.a) if width > 0 else (self.a + self.b) / 2.0


def _tick_count(length: float, each: int, most: int = 10) -> int:
    """About how many labels an axis of this length gets: one every `each` pixels, never so many that a large picture turns into a net of lines."""
    return max(2, min(most, int(length // each)))


def _label_room(fm: QFontMetrics, span: tuple, length: float) -> float:
    """The room that the labels of a y axis of this length need on its left."""
    return max((fm.horizontalAdvance(label) for _, label in nice_ticks(*span, _tick_count(length, _Y_EACH))), default=0) + 10.0


def _draw_y_axis(p: QPainter, t: theme.Tokens, plot: QRectF, span: tuple) -> None:
    scale = _Scale(span, plot.bottom(), plot.top())
    for value, label in nice_ticks(*span, _tick_count(plot.height(), _Y_EACH)):
        y = scale.pos(value)
        p.setPen(QPen(QColor(t.grid), 1))
        p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        p.setPen(QColor(t.text_dim))
        p.drawText(QRectF(plot.left() - 200.0, y - 8.0, 195.0, 16.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)


def _draw_x_axis(p: QPainter, t: theme.Tokens, plot: QRectF, span: tuple, right_edge: float) -> list:
    """Grid lines and labels of a number axis under the picture; labels that would run into the one before are left out. Returns their boxes."""
    scale = _Scale(span, plot.left(), plot.right())
    fm = QFontMetrics(p.font())
    ticks = nice_ticks(*span, _tick_count(plot.width(), 56))
    boxes: list = []
    last = -1e9
    for value, label in ticks:
        x = scale.pos(value)
        p.setPen(QPen(QColor(t.grid), 1))
        p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        w = fm.horizontalAdvance(label) + 2.0
        left = min(max(x - w / 2.0, plot.left() - 10.0), right_edge - w)
        if left > last + 6.0:
            box = QRectF(left, plot.bottom() + 2.0, w, 15.0)
            p.setPen(QColor(t.text_dim))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
            boxes.append(box)
            last = left + w
    p.setPen(QPen(QColor(t.border_strong), 1))
    p.drawLine(plot.bottomLeft(), plot.bottomRight())
    p.drawLine(plot.topLeft(), plot.bottomLeft())
    return boxes


# ------------------------------------------------------------------------------------------------------------------ what the drawing surfaces share
class _Canvas(QWidget):
    """Focus, hover, tool tips, the marker of the keys and fading. A subclass says what can be picked: `hit(x, y)` gives a key or None, `tip_lines(key)` the
    words about it, `anchor(key)` where it is, `step(key, qt_key)` the next key for an arrow key, `first_key()` where the keys start, `activate(key)` reports
    a pick and `draw(painter, tokens)` paints."""

    def __init__(self, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.dimmed = False
        self.hover = None                                   # the key under the pointer
        self.marker = None                                  # the key that the arrow keys moved to, or that was clicked
        self._pressed = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if thememgr is not None:
            thememgr.changed.connect(self._theme_changed)

    def _theme_changed(self, _name: str) -> None:
        self.update()

    def set_dimmed(self, dimmed: bool) -> None:
        self.dimmed = bool(dimmed)
        self.hover = self._pressed = None
        if self.dimmed:
            QToolTip.hideText()
        self.update()

    def forget_marks(self) -> None:
        self.hover = self.marker = self._pressed = None

    def tip_at(self, x: float, y: float) -> list:
        """The lines of the tool tip at a place; [] for none."""
        key = self.hit(x, y)
        return self.tip_lines(key) if key is not None else []

    def set_marker(self, key, show: bool = True) -> None:
        """Move the marker of the keys to `key`; `show` its tool tip."""
        self.marker = key
        if key is not None:
            self.setAccessibleDescription(" ".join(self.tip_lines(key)))
            self.reveal(key)
            if show and self.isVisible():
                QToolTip.showText(self.mapToGlobal(self.anchor(key).toPoint()), tool_tip(self.tip_lines(key)), self)
        self.update()

    def reveal(self, key) -> None:
        """Scroll so that `key` can be seen (only a canvas in a scroll area needs this)."""

    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ToolTip:
            lines = [] if self.dimmed else self.tip_at(ev.pos().x(), ev.pos().y())
            if lines:
                QToolTip.showText(ev.globalPos(), tool_tip(lines), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(ev)

    def mouseMoveEvent(self, ev) -> None:
        x, y = ev.position().x(), ev.position().y()
        key = None if self.dimmed else self.hit(x, y)
        if key != self.hover:
            self.hover = key
            if key is None:
                QToolTip.hideText()
            else:
                QToolTip.showText(ev.globalPosition().toPoint(), tool_tip(self.tip_lines(key)), self)
            self.hover_changed()
            self.update()
        self.setCursor(Qt.CursorShape.PointingHandCursor if key is not None else Qt.CursorShape.ArrowCursor)

    def hover_changed(self) -> None:
        pass

    def leaveEvent(self, ev) -> None:
        if self.hover is not None:
            self.hover = None
            self.hover_changed()
            self.update()
        super().leaveEvent(ev)

    def mousePressEvent(self, ev) -> None:
        if ev.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(ev)
            return
        self._pressed = None if self.dimmed else self.hit(ev.position().x(), ev.position().y())
        ev.accept()

    def mouseReleaseEvent(self, ev) -> None:
        if ev.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(ev)
            return
        pressed, self._pressed = self._pressed, None
        key = None if self.dimmed else self.hit(ev.position().x(), ev.position().y())
        ev.accept()
        if key is not None and key == pressed:
            self.marker = key
            self.update()
            self.activate(key)

    def focusInEvent(self, ev) -> None:
        super().focusInEvent(ev)
        if ev.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason) and not self.dimmed:
            self.set_marker(self.marker if self.marker is not None else self.first_key(), show=False)
        self.update()

    def focusOutEvent(self, ev) -> None:
        super().focusOutEvent(ev)
        QToolTip.hideText()
        self.update()

    def keyPressEvent(self, ev) -> None:
        key = ev.key()
        if ev.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier) or key not in _NAVIGATION + _PICKING:
            super().keyPressEvent(ev)
            return
        ev.accept()
        if self.dimmed:
            return
        if key in _NAVIGATION:
            new = self.first_key() if self.marker is None else self.step(self.marker, key)
            if new is not None:
                self.set_marker(new)
        elif self.marker is not None and not ev.isAutoRepeat():
            self.activate(self.marker)

    def paintEvent(self, _ev) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(t.panel))
        if self.dimmed:
            p.setOpacity(FADED)
        self.draw(p, t)
        p.setOpacity(1.0)
        if self.hasFocus():
            seen = self.visibleRegion().boundingRect()
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(t.accent_text), 2))
            p.drawRoundedRect(QRectF(seen if not seen.isEmpty() else self.rect()).adjusted(1, 1, -1, -1), 5, 5)
        p.end()


def _scroll_area(parent: QWidget, canvas: QWidget) -> QScrollArea:
    area = QScrollArea(parent)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    area.setWidget(canvas)
    canvas.setAutoFillBackground(False)
    return area


def _bar_width(widget: QWidget) -> int:
    return widget.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, widget) or 14


def _nearest(places, x: float, y: float, limit: float = HIT_PX):
    """The key of the nearest of [(key, QPointF)] within `limit` pixels of (x, y), None when there is none; of two equally near ones the later."""
    best, found = limit * limit, None
    for key, at in places:
        away = (at.x() - x) ** 2 + (at.y() - y) ** 2
        if away <= best:
            best, found = away, key
    return found


# ------------------------------------------------------------------------------------------------------------------ one picture for each participant
@dataclass
class Panel:
    """One participant's picture: the pairs of values, the rank correlation (None without one) and the number of pairs."""
    pid: str
    points: list                                     # [(minute_s, x value, y value)] in time order
    rho: float | None
    n: int

    @property
    def header(self) -> str:
        if self.rho is None:
            return f"{self.pid} - {no_number_words(self.n)} ({self.n} min)"
        return f"{self.pid} - rank correlation {rho_text(self.rho)} ({self.n} min)"


def _point_lines(pid: str, point: tuple, x: Variable, y: Variable, clock: LocalClock, lag_min: int) -> list:
    minute, x_value, y_value = point
    later = f" (at {clock.hhmm(minute + 60 * lag_min)})" if lag_min else ""
    return [f"{pid}, {clock.full_day(minute)}, {clock.hhmm(minute)}", f"{x.label}: {value_text(x, x_value)}",
            f"{y.label}: {value_text(y, y_value)}{later}", "Click to show this moment."]


def _second_title(y: Variable, lag_min: int) -> str:
    return f"{y.title}, {lag_words(lag_min)}" if lag_min else y.title


class _GridCanvas(_Canvas):
    PANEL_MIN_W, PANEL_MIN_H, PANEL_MAX_H = 268, 190, 360
    HEAD_H, FOOT_H, SIDE = 30, 24, 12

    def __init__(self, owner, thememgr=None):
        super().__init__(thememgr)
        self.owner = owner
        self.panels: list = []
        self.x = self.y = Variable("", "")
        self.clock = LocalClock("UTC")
        self.lag_min = 0
        self.x_range = self.y_range = (0.0, 1.0)
        self.columns, self.panel_h = 1, float(self.PANEL_MIN_H)
        self.setAccessibleName("One picture for each participant")

    def set_data(self, panels: list, x: Variable, y: Variable, clock: LocalClock, lag_min: int) -> None:
        self.panels, self.x, self.y, self.clock, self.lag_min = list(panels), x, y, clock, lag_min
        self.x_range = value_range(point[1] for panel in self.panels for point in panel.points)
        self.y_range = value_range(point[2] for panel in self.panels for point in panel.points)
        self.forget_marks()
        self.setAccessibleDescription(" ".join(panel.header + "." for panel in self.panels))

    def relayout(self, room_w: int, room_h: int) -> None:
        """When all pictures can be seen at once, the number of columns that makes them largest; else as many columns as fit and a height at which the rows
        that are seen are seen whole."""
        n = max(1, len(self.panels))
        most = max(1, min(n, room_w // self.PANEL_MIN_W))
        fitting: list = []                                       # (how large a picture comes out, less empty places, columns, its height)
        for columns in range(1, most + 1):
            width, height = room_w / columns, room_h // -(-n // columns)
            if height >= self.PANEL_MIN_H:
                empty = columns * -(-n // columns) - n
                fitting.append((min(width, 1.25 * height), -empty, columns, float(max(self.PANEL_MIN_H, min(height, width)))))
        if fitting:
            _size, _empty, self.columns, self.panel_h = max(fitting)
        else:
            self.columns = most
            seen = max(1, room_h // self.PANEL_MIN_H)
            self.panel_h = float(max(self.PANEL_MIN_H, min(self.PANEL_MAX_H, room_h // seen)))
        self.setMinimumHeight(math.ceil(-(-n // self.columns) * self.panel_h - 1e-6))      # (the last row is never cut by a part of a pixel)
        self.update()

    def index_of(self, pid: str):
        return next((i for i, panel in enumerate(self.panels) if panel.pid == pid), None)

    def panel_rect(self, i: int) -> QRectF:
        w = self.width() / self.columns
        return QRectF((i % self.columns) * w, (i // self.columns) * self.panel_h, w, self.panel_h)

    def plot_rect(self, i: int) -> QRectF:
        box = self.panel_rect(i)
        height = box.height() - self.HEAD_H - self.FOOT_H
        left = _label_room(QFontMetrics(_font(self.font(), theme.FONT_PX["caption"])), self.y_range, height)
        return QRectF(box.x() + self.SIDE / 2.0 + left, box.y() + self.HEAD_H, box.width() - self.SIDE - left - 6.0, height)

    def point_pos(self, pid: str, minute_s: int):
        """Where the dot of a minute of a participant is; None when there is none."""
        i = self.index_of(pid)
        if i is None:
            return None
        return next((at for key, at in self._places(i) if key[1] == minute_s), None)

    def _places(self, i: int) -> list:
        plot = self.plot_rect(i)
        across, up = _Scale(self.x_range, plot.left(), plot.right()), _Scale(self.y_range, plot.bottom(), plot.top())
        pid = self.panels[i].pid
        return [((pid, minute), QPointF(across.pos(x), up.pos(y))) for minute, x, y in self.panels[i].points]

    def hit(self, x: float, y: float):
        for i in range(len(self.panels)):
            if self.panel_rect(i).contains(QPointF(x, y)):
                return _nearest(self._places(i), x, y)
        return None

    def _point(self, key):
        i = self.index_of(key[0])
        return next(point for point in self.panels[i].points if point[0] == key[1])

    def tip_lines(self, key) -> list:
        return _point_lines(key[0], self._point(key), self.x, self.y, self.clock, self.lag_min)

    def tip_at(self, x: float, y: float) -> list:
        key = self.hit(x, y)
        if key is not None:
            return self.tip_lines(key)
        for i, panel in enumerate(self.panels):
            box = self.panel_rect(i)
            if box.contains(QPointF(x, y)) and y < box.y() + self.HEAD_H:
                return [panel.header]
        return []

    def anchor(self, key) -> QPointF:
        return self.point_pos(*key) or QPointF()

    def first_key(self):
        return next(((panel.pid, panel.points[0][0]) for panel in self.panels if panel.points), None)

    def step(self, key, pressed):
        i = self.index_of(key[0])
        points = self.panels[i].points
        j = next(k for k, point in enumerate(points) if point[0] == key[1])
        if pressed in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            others = [k for k, panel in enumerate(self.panels) if panel.points]
            at = others.index(i) + (-1 if pressed in (Qt.Key.Key_Up, Qt.Key.Key_PageUp) else 1)
            i = others[max(0, min(len(others) - 1, at))]
            points = self.panels[i].points
            j = min(j, len(points) - 1)
        elif pressed == Qt.Key.Key_Home:
            j = 0
        elif pressed == Qt.Key.Key_End:
            j = len(points) - 1
        else:
            j = max(0, min(len(points) - 1, j + (-1 if pressed == Qt.Key.Key_Left else 1)))
        return self.panels[i].pid, points[j][0]

    def reveal(self, key) -> None:
        at = self.point_pos(*key)
        if at is not None:
            box = self.panel_rect(self.index_of(key[0]))
            self.owner.area.ensureVisible(int(at.x()), int(box.y()), 20, 0)
            self.owner.area.ensureVisible(int(at.x()), int(at.y()), 20, 20)

    def activate(self, key) -> None:
        self.owner.pointClicked.emit(key[0], key[1])

    def draw(self, p: QPainter, t: theme.Tokens) -> None:
        caption, head = _font(self.font(), theme.FONT_PX["caption"]), _font(self.font(), theme.FONT_PX["small"], True)
        shown = self.visibleRegion().boundingRect()
        for i, panel in enumerate(self.panels):
            box = self.panel_rect(i)
            if not shown.isEmpty() and not box.toAlignedRect().intersects(shown):
                continue
            plot = self.plot_rect(i)
            p.setFont(head)
            p.setPen(QColor(t.text))
            _elided(p, QRectF(box.x() + self.SIDE / 2.0, box.y() + 3.0, box.width() - self.SIDE, self.HEAD_H - 6.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, panel.header)
            p.setFont(caption)
            _draw_y_axis(p, t, plot, self.y_range)
            _draw_x_axis(p, t, plot, self.x_range, box.right() - 1.0)
            if not panel.points:
                p.setPen(QColor(t.text_dim))
                p.drawText(plot, Qt.AlignmentFlag.AlignCenter, "no minute with both values")
            for _key, at in self._places(i):
                _dot(p, at, t.series[0], t.panel)
        for key in (self.marker if self.hasFocus() else None, self.hover):
            at = self.point_pos(*key) if key is not None else None
            if at is not None:
                _dot(p, at, t.series[0], t.panel, DOT_R + 1.0)
                _marked(p, at, t)


class ScatterGrid(QWidget):
    """One picture for each participant, all with the same axes: the first value across, the second one up."""

    pointClicked = Signal(str, object)
    TITLE_H = 20

    def __init__(self, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.canvas = _GridCanvas(self, thememgr)
        self.area = _scroll_area(self, self.canvas)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusProxy(self.canvas)
        self.setMinimumSize(320, MIN_PICTURE_H)
        if thememgr is not None:
            thememgr.changed.connect(self._theme_changed)

    def _theme_changed(self, _name: str) -> None:
        self.update()

    def set_data(self, panels: list, x: Variable, y: Variable, clock: LocalClock, lag_min: int = 0) -> None:
        self.canvas.set_data(panels, x, y, clock, lag_min)
        self.area.verticalScrollBar().setValue(0)
        self._relayout()
        self.update()

    def set_dimmed(self, dimmed: bool) -> None:
        self.canvas.set_dimmed(dimmed)

    def titles(self) -> tuple:
        """(the title of the upward axis, the title of the axis across) as they are written."""
        return f"{UP} {_second_title(self.canvas.y, self.canvas.lag_min)}", f"{self.canvas.x.title} {RIGHT}"

    def more_words(self) -> str:
        """That there are pictures further down, "" when all of them are seen."""
        return "Scroll down for more participants." if self.canvas.minimumHeight() > self.area.height() else ""

    def across_box(self) -> QRectF:
        """Where the title of the axis across is written: right under the last pictures, at the bottom when they fill the room."""
        under = self.TITLE_H + self.canvas.minimumHeight() + 2.0
        return QRectF(8.0, min(float(self.height() - self.TITLE_H), under), self.width() - 16.0, self.TITLE_H - 2.0)

    def _relayout(self) -> None:
        """Lay out the pictures in the room between the two titles; the area ends under the last of them when they do not fill it."""
        room = max(1, self.height() - 2 * self.TITLE_H)
        self.canvas.relayout(max(1, self.width() - _bar_width(self)), room)
        self.area.setGeometry(0, self.TITLE_H, self.width(), max(1, min(room, self.canvas.minimumHeight())))

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._relayout()

    def sizeHint(self) -> QSize:
        return QSize(860, 420)

    def paintEvent(self, _ev) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(t.panel))
        up, across = self.titles()
        room, more = self.width() - 16.0, self.more_words()
        if more:
            p.setFont(_font(self.font(), theme.FONT_PX["caption"]))
            p.setPen(QColor(t.text_dim))
            width = QFontMetrics(p.font()).horizontalAdvance(more) + 2.0
            p.drawText(QRectF(self.width() - 8.0 - width, 1, width, self.TITLE_H - 2), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, more)
            room -= width + 12.0
        p.setFont(_font(self.font(), theme.FONT_PX["small"], True))
        p.setPen(QColor(t.text))
        _elided(p, QRectF(8, 1, room, self.TITLE_H - 2), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, up)
        _elided(p, self.across_box(), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, across)
        p.end()


# ------------------------------------------------------------------------------------------------------------------ everyone in one picture
class TogetherScatter(_Canvas):
    """Every participant's pairs of values in one picture: grey, with those of one participant (the chosen one, or the one pointed at) on top in the accent
    colour. No number is worked out from this cloud: minutes of different people do not belong into one."""

    pointClicked = Signal(str, object)
    TOP, FOOT, SIDE = 44, 40, 14

    def __init__(self, thememgr=None, parent: QWidget | None = None):
        super().__init__(thememgr, parent)
        self.canvas = self
        self.points: dict = {}
        self.x = self.y = Variable("", "")
        self.clock = LocalClock("UTC")
        self.lag_min = 0
        self.chosen = None                                          # the participant chosen in the list
        self.x_range = self.y_range = (0.0, 1.0)
        self.setMinimumSize(320, MIN_PICTURE_H)
        self.setAccessibleName("All participants in one picture")

    def set_data(self, points: dict, x: Variable, y: Variable, clock: LocalClock, lag_min: int = 0) -> None:
        """`points`: {pid: [(minute_s, x value, y value)]}."""
        self.points = {pid: list(found) for pid, found in points.items()}
        self.x, self.y, self.clock, self.lag_min = x, y, clock, lag_min
        self.x_range = value_range(point[1] for found in self.points.values() for point in found)
        self.y_range = value_range(point[2] for found in self.points.values() for point in found)
        self.forget_marks()
        self.setAccessibleDescription(f"{sum(map(len, self.points.values()))} minutes of {people_words(len(self.points))}.")
        self.update()

    def set_highlight(self, pid) -> None:
        self.chosen = pid
        self.update()

    def highlighted(self):
        """The participant whose dots are drawn on top: the one under the pointer, else the one at the marker of the keys, else the chosen one."""
        for key in (self.hover, self.marker if self.hasFocus() else None):
            if key is not None:
                return key[0]
        return self.chosen if self.chosen in self.points else None

    def titles(self) -> tuple:
        return f"{UP} {_second_title(self.y, self.lag_min)}", f"{self.x.title} {RIGHT}"

    def legend(self) -> list:
        """[(colour role, words)]: "accent" and "quiet"."""
        pid = self.highlighted()
        if pid is None:
            return [("quiet", "every dot is one minute of one person (point at a dot, or choose a participant, to highlight one)")]
        return [("accent", pid), ("quiet", "everyone else")]

    def plot_rect(self) -> QRectF:
        height = max(1.0, self.height() - self.TOP - self.FOOT)
        left = _label_room(QFontMetrics(_font(self.font(), theme.FONT_PX["caption"])), self.y_range, height)
        return QRectF(self.SIDE / 2.0 + left, float(self.TOP), max(1.0, self.width() - self.SIDE - left - 8.0), height)

    def _places(self) -> list:
        """[(key, QPointF)] with the highlighted participant's last, so that it wins where dots lie on each other."""
        plot = self.plot_rect()
        across, up = _Scale(self.x_range, plot.left(), plot.right()), _Scale(self.y_range, plot.bottom(), plot.top())
        top = self.chosen
        order = sorted(self.points, key=lambda pid: pid == top)
        return [((pid, minute), QPointF(across.pos(x), up.pos(y))) for pid in order for minute, x, y in self.points[pid]]

    def point_pos(self, pid: str, minute_s: int):
        return next((at for key, at in self._places() if key == (pid, minute_s)), None)

    def hit(self, x: float, y: float):
        return _nearest(self._places(), x, y)

    def tip_lines(self, key) -> list:
        point = next(point for point in self.points[key[0]] if point[0] == key[1])
        return _point_lines(key[0], point, self.x, self.y, self.clock, self.lag_min)

    def hover_changed(self) -> None:
        self.update()

    def anchor(self, key) -> QPointF:
        return self.point_pos(*key) or QPointF()

    def first_key(self):
        pid = self.chosen if self.points.get(self.chosen) else next((pid for pid, found in self.points.items() if found), None)
        return None if pid is None else (pid, self.points[pid][0][0])

    def step(self, key, pressed):
        pid = key[0]
        j = next(k for k, point in enumerate(self.points[pid]) if point[0] == key[1])
        if pressed in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            people = [name for name, found in self.points.items() if found]
            at = people.index(pid) + (-1 if pressed in (Qt.Key.Key_Up, Qt.Key.Key_PageUp) else 1)
            pid = people[max(0, min(len(people) - 1, at))]
            j = min(j, len(self.points[pid]) - 1)
        elif pressed == Qt.Key.Key_Home:
            j = 0
        elif pressed == Qt.Key.Key_End:
            j = len(self.points[pid]) - 1
        else:
            j = max(0, min(len(self.points[pid]) - 1, j + (-1 if pressed == Qt.Key.Key_Left else 1)))
        return pid, self.points[pid][j][0]

    def activate(self, key) -> None:
        self.pointClicked.emit(key[0], key[1])

    def sizeHint(self) -> QSize:
        return QSize(860, 420)

    def draw(self, p: QPainter, t: theme.Tokens) -> None:
        plot = self.plot_rect()
        small, caption = _font(self.font(), theme.FONT_PX["small"], True), _font(self.font(), theme.FONT_PX["caption"])
        up, across = self.titles()
        p.setFont(small)
        p.setPen(QColor(t.text))
        _elided(p, QRectF(8, 2, self.width() - 16, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, up)
        p.setFont(caption)
        fm, left = QFontMetrics(caption), 10.0
        for role, words in self.legend():                                       # the second line: which colour is whom
            _dot(p, QPointF(left + 4.0, 30.0), t.accent_text if role == "accent" else _quiet(t), t.panel)
            p.setPen(QColor(t.text_dim))
            w = min(fm.horizontalAdvance(words) + 2.0, self.width() - left - 22.0)
            _elided(p, QRectF(left + 13.0, 22.0, w, 16.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, words)
            left += 13.0 + w + 16.0
        _draw_y_axis(p, t, plot, self.y_range)
        _draw_x_axis(p, t, plot, self.x_range, self.width() - 2.0)
        p.setFont(small)
        p.setPen(QColor(t.text))
        _elided(p, QRectF(8, self.height() - 20.0, self.width() - 16, 18), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, across)
        if not any(self.points.values()):
            p.setPen(QColor(t.text_dim))
            p.drawText(plot, Qt.AlignmentFlag.AlignCenter, "no minute with both values")
        top, places = self.highlighted(), self._places()
        for key, at in places:
            if key[0] != top:
                _dot(p, at, _quiet(t), t.panel)
        for key, at in places:
            if key[0] == top:
                _dot(p, at, t.accent_text, t.panel, DOT_R + 0.8)
        for key in (self.marker if self.hasFocus() else None, self.hover):
            at = self.point_pos(*key) if key is not None else None
            if at is not None:
                _marked(p, at, t)


# ------------------------------------------------------------------------------------------------------------------ the overview
class _MatrixCanvas(_Canvas):
    LABEL_MIN_W, LABEL_MAX_W, HEADER_MIN_H, HEADER_MAX_H = 150, 262, 90, 190
    CELL_MAX_W, CELL_MAX_H = 96, 54

    def __init__(self, owner, thememgr=None):
        super().__init__(thememgr)
        self.owner = owner
        self.variables: list = []
        self.summaries: dict = {}
        self.lag_min = 0
        self.shared: frozenset = frozenset()                  # the columns whose values several of the people have in common
        self.label_w, self.header_h, self.cell_w = float(self.LABEL_MIN_W), float(self.HEADER_MIN_H), 40.0
        self.tops: list = [self.header_h]                     # the top of every row, and the bottom of the last one
        self.row_lines: list = []
        self.column_lines: list = []
        self.setAccessibleName("Overview of the values")

    def set_data(self, variables: list, summaries: dict, lag_min: int, shared: frozenset = frozenset()) -> None:
        columns = [v.column for v in variables]
        self.shared = frozenset(shared)
        if columns != [v.column for v in self.variables]:
            self.forget_marks()
        self.variables, self.summaries, self.lag_min = list(variables), summaries, lag_min
        self.hover = None
        self.setAccessibleDescription(f"A square of {len(columns)} values. Each cell compares the value of its row with the value of its column. "
                                      "Move with the arrow keys and press Enter to look at a pair.")

    # ---- places
    def _fonts(self) -> tuple:
        return (_font(self.font(), theme.FONT_PX["small"]), _font(self.font(), theme.FONT_PX["caption"]),
                _font(self.font(), theme.FONT_PX["caption"], True))

    def relayout(self, room_w: int, room_h: int, bar: int) -> None:
        names, n = [v.label for v in self.variables], len(self.variables)
        row_font, column_font, cell_font = self._fonts()
        row_fm, column_fm, cell_fm = QFontMetrics(row_font), QFontMetrics(column_font), QFontMetrics(cell_font)
        row_line, column_line = row_fm.height(), column_fm.height()
        least_w = max(cell_fm.horizontalAdvance("-0.00") + 8, 2 * column_line + 4)
        least_h = max(cell_fm.height() + 4, 20)
        longest = max((QFontMetrics(_font(row_font, theme.FONT_PX["small"], True)).horizontalAdvance(name) for name in names), default=0)
        want = min(self.LABEL_MAX_W, longest + 14)
        room = room_w - n * least_w - 2
        label_w = want if room >= want else room if room >= 190 else min(want, 220)      # too wide anyway: the names keep their room
        self.label_w = float(max(self.LABEL_MIN_W, label_w))
        self.cell_w = float(max(least_w, min(self.CELL_MAX_W, int(room_w - self.label_w - 2) // max(1, n))))
        bold_column = QFontMetrics(_font(column_font, theme.FONT_PX["caption"], True))
        header = next((h for h in range(self.HEADER_MIN_H, self.HEADER_MAX_H, 8) if all(_fits(bold_column, name, h - 12, 2) for name in names)),
                      self.HEADER_MAX_H)
        self.header_h = float(header)
        self.column_lines = [wrap_lines(bold_column, name, header - 12, 2) for name in names]
        bold_row = QFontMetrics(_font(row_font, theme.FONT_PX["small"], True))                   # room for the bold name of a marked row
        self.row_lines = [wrap_lines(bold_row, name, self.label_w - 12, 2) for name in names]
        wide = self.label_w + n * self.cell_w + 2
        if wide > room_w + bar:
            room_h -= bar
        height = float(max(least_h, min(self.CELL_MAX_H, int(room_h - self.header_h - 2) // max(1, n))))
        self.tops = [self.header_h]
        for lines in self.row_lines:
            self.tops.append(self.tops[-1] + max(height, len(lines) * row_line + 2.0))
        self.setMinimumSize(int(wide), int(self.tops[-1] + 2))
        self.update()

    def _index(self, column: str):
        return next((i for i, v in enumerate(self.variables) if v.column == column), None)

    def cell_rect(self, a: str, b: str) -> QRectF:
        """The cell in the row of the column `a` and the column of `b`."""
        i, j = self._index(a), self._index(b)
        if i is None or j is None or i >= len(self.tops) - 1:
            return QRectF()
        return QRectF(self.label_w + j * self.cell_w, self.tops[i], self.cell_w, self.tops[i + 1] - self.tops[i])

    def corner(self) -> QPointF:
        """The top left corner of what is seen of a square that is scrolled: the names and the colour key stay at the edges there."""
        return QPointF(self.owner.area.horizontalScrollBar().value(), self.owner.area.verticalScrollBar().value())

    def row_label_rect(self, i: int) -> QRectF:
        return QRectF(self.corner().x(), self.tops[i], self.label_w, self.tops[i + 1] - self.tops[i])

    def column_label_rect(self, j: int) -> QRectF:
        return QRectF(self.label_w + j * self.cell_w, self.corner().y(), self.cell_w, self.header_h)

    def legend_rect(self) -> QRectF:
        """The corner above the row names and left of the column names: the colour key stands there."""
        at = self.corner()
        return QRectF(at.x(), at.y(), self.label_w, self.header_h)

    def label_boxes(self) -> list:
        """[(kind "row" or "column", column, QRectF that the words take, lines)] of every name as it is painted."""
        row_font, column_font, _cell = self._fonts()
        row_fm = QFontMetrics(_font(row_font, theme.FONT_PX["small"], True))
        column_fm = QFontMetrics(_font(column_font, theme.FONT_PX["caption"], True))
        out: list = []
        for i, variable in enumerate(self.variables):
            box, lines = self.row_label_rect(i), self.row_lines[i]
            w, h = max(row_fm.horizontalAdvance(line) for line in lines), len(lines) * row_fm.height()
            out.append(("row", variable.column, QRectF(box.right() - 6.0 - w, box.center().y() - h / 2.0, w, h), lines))
            box, lines = self.column_label_rect(i), self.column_lines[i]
            w, h = len(lines) * column_fm.height(), max(column_fm.horizontalAdvance(line) for line in lines)     # turned: width and height change places
            out.append(("column", variable.column, QRectF(box.center().x() - w / 2.0, box.bottom() - 6.0 - h, w, h), lines))
        return out

    def hit(self, x: float, y: float):
        names = self.legend_rect()                                           # what lies under the names cannot be seen, so it cannot be picked
        if x < names.right() or y < names.bottom() or not self.variables or y >= self.tops[-1]:
            return None
        j = int((x - self.label_w) // self.cell_w)
        i = bisect_left(self.tops, y + 1e-9) - 1
        if not (0 <= j < len(self.variables) and 0 <= i < len(self.variables)) or i == j:
            return None
        return self.variables[i].column, self.variables[j].column

    def number_is_cut(self, a: str, b: str) -> bool:
        """Would the names of a scrolled square cover a part of the number of this cell? Such a cell shows its colour only: half a number beside a name
        reads as another one."""
        box, names = self.cell_rect(a, b), self.legend_rect()
        fm = QFontMetrics(self._fonts()[2])
        return (box.center().x() - fm.horizontalAdvance(self.cell_text(a, b)) / 2.0 < names.right()
                or box.center().y() - fm.height() / 2.0 < names.bottom())

    # ---- words
    def summary_of(self, key):
        return self.summaries.get(key)

    def cell_text(self, a: str, b: str) -> str:
        """What stands in the cell: "" on the diagonal, a dash without a number."""
        if a == b:
            return ""
        found = self.summaries.get((a, b))
        return DASH if found is None or found.median is None else rho_text(found.median)

    def tip_lines(self, key) -> list:
        a, b = (self.variables[self._index(column)] for column in key)
        lines = [f"Row: {a.title}", f"Column: {_second_title(b, self.lag_min)}"]
        found = self.summaries.get(key)
        if found is None or found.median is None:
            most = max((n for _, n in found.per_person.values()), default=0) if found is not None else 0
            lines.append(f"No number: {no_number_words(most)}.")
        else:
            side = ("no common direction" if rho_text(found.median) == "0.00" else
                    f"{found.same_direction} of {found.people} in the same direction")
            lines.append(f"{rho_text(found.median)}: median of {people_words(found.people)}, {side}, {minutes_words(found.minutes)}")
        if self.shared.intersection(key):
            lines.append(SHARED_TIP)
        return lines + ["Click to look closer."]

    def tip_at(self, x: float, y: float) -> list:
        key = self.hit(x, y)
        if key is not None:
            return self.tip_lines(key)
        point, names = QPointF(x, y), self.legend_rect()
        beside, above = x < names.right(), y < names.bottom()                # in the band of the row names, of the column names, or in both
        if beside != above:
            for i, variable in enumerate(self.variables):
                if (self.row_label_rect(i) if beside else self.column_label_rect(i)).contains(point):
                    return [variable.title] + ([variable.description] if variable.description else [])
        return []

    # ---- keys
    def anchor(self, key) -> QPointF:
        return self.cell_rect(*key).center()

    def first_key(self):
        return (self.variables[0].column, self.variables[1].column) if len(self.variables) > 1 else None

    def step(self, key, pressed):
        n = len(self.variables)
        i, j = self._index(key[0]), self._index(key[1])
        if pressed in (Qt.Key.Key_Home, Qt.Key.Key_End):
            j = (0 if i else 1) if pressed == Qt.Key.Key_Home else (n - 1 if i != n - 1 else n - 2)
        else:
            down, right = {Qt.Key.Key_Left: (0, -1), Qt.Key.Key_Right: (0, 1), Qt.Key.Key_Up: (-1, 0), Qt.Key.Key_Down: (1, 0),
                           Qt.Key.Key_PageUp: (-n, 0), Qt.Key.Key_PageDown: (n, 0)}[pressed]
            if abs(down) == n:
                new_i = 0 if down < 0 else n - 1
                if new_i == j:
                    new_i += 1 if down < 0 else -1
                i = new_i
            else:
                new_i, new_j = i + down, j + right
                if new_i == new_j:                                     # the empty diagonal is stepped over
                    new_i, new_j = new_i + down, new_j + right
                if 0 <= new_i < n and 0 <= new_j < n:
                    i, j = new_i, new_j
        return self.variables[i].column, self.variables[j].column

    def reveal(self, key) -> None:
        """Scroll until the cell is seen beside and below the names."""
        box, area = self.cell_rect(*key), self.owner.area
        if box.isEmpty():
            return
        for bar, low, high, names, room in ((area.horizontalScrollBar(), box.left(), box.right(), self.label_w, area.viewport().width()),
                                            (area.verticalScrollBar(), box.top(), box.bottom(), self.header_h, area.viewport().height())):
            if low - names < bar.value():
                bar.setValue(math.floor(low - names))
            elif high > bar.value() + room:
                bar.setValue(math.ceil(high - room))

    def activate(self, key) -> None:
        self.owner.cellClicked.emit(key[0], key[1])

    def hover_changed(self) -> None:
        self.update()

    # ---- painting
    def draw(self, p: QPainter, t: theme.Tokens) -> None:
        if not self.variables or len(self.tops) != len(self.variables) + 1:
            return
        row_font, column_font, cell_font = self._fonts()
        marks = [key for key in (self.hover, self.marker if self.hasFocus() else None) if key is not None]
        rows, columns = {key[0] for key in marks}, {key[1] for key in marks}
        p.setFont(cell_font)
        for a in self.variables:
            for b in self.variables:
                if a.column == b.column:
                    continue
                box = self.cell_rect(a.column, b.column).adjusted(1, 1, -1, -1)
                found = self.summaries.get((a.column, b.column))
                if found is None or found.median is None:
                    p.setPen(QPen(QColor(t.border), 1))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)
                    p.setPen(QColor(t.text_dim))
                else:
                    fill = cell_fill(found.median, t)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(fill))
                    p.drawRoundedRect(box, 3, 3)
                    p.setPen(QColor(ink_on(fill)))
                if not self.number_is_cut(a.column, b.column):
                    p.drawText(box, Qt.AlignmentFlag.AlignCenter, self.cell_text(a.column, b.column))
        for key in marks:
            box = self.cell_rect(*key)
            if not box.isEmpty():
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(t.text), 2.0))
                p.drawRoundedRect(box, 4, 4)
        self._draw_names(p, t, row_font, column_font, rows, columns)         # last: they stand over the cells that are scrolled under them
        self._draw_legend(p, t)

    def _draw_names(self, p: QPainter, t: theme.Tokens, row_font: QFont, column_font: QFont, rows: set, columns: set) -> None:
        """The names along the left and the top edge of what is seen, each band on its own ground; those of the marked cells in bold."""
        corner = self.legend_rect()
        row_band = QRectF(corner.left(), corner.bottom(), self.label_w, self.height() - corner.bottom())
        column_band = QRectF(corner.right(), corner.top(), self.width() - corner.right(), self.header_h)
        opacity = p.opacity()
        p.setOpacity(1.0)                                                    # (also in a faded picture no cell shows through)
        for ground in (row_band, column_band, corner):
            p.fillRect(ground, QColor(t.panel))
        p.setOpacity(opacity)
        for kind, column, box, lines in self.label_boxes():
            marked = column in (rows if kind == "row" else columns)
            font = _font(row_font if kind == "row" else column_font, theme.FONT_PX["small" if kind == "row" else "caption"], marked)
            p.save()
            p.setClipRect(row_band if kind == "row" else column_band)
            p.setFont(font)
            p.setPen(QColor(t.text if marked else t.text_dim))
            height = QFontMetrics(font).height()
            if kind == "row":
                for k, line in enumerate(lines):
                    p.drawText(QRectF(corner.left() + 2.0, box.y() + k * height, self.label_w - 8.0, height),
                               Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, line)
            else:
                p.translate(box.x(), corner.bottom() - 6.0)
                p.rotate(-90)
                for k, line in enumerate(lines):
                    p.drawText(QRectF(0.0, k * height, self.header_h - 8.0, height), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
            p.restore()

    def legend_lines(self) -> list:
        return ["Red: both higher together", "Blue: one higher, one lower", "Grey: no steady pattern", f"{DASH}  no number (see tool tip)"]

    def _draw_legend(self, p: QPainter, t: theme.Tokens) -> None:
        corner = self.legend_rect()
        p.save()
        p.translate(corner.topLeft())
        left, width = 6.0, corner.width() - 18.0
        gradient = QLinearGradient(left, 0.0, left + width, 0.0)
        for rho in (-1.0, -0.5, 0.0, 0.5, 1.0):
            gradient.setColorAt((rho + 1.0) / 2.0, QColor(cell_fill(rho, t)))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(gradient)
        p.drawRoundedRect(QRectF(left, 3.0, width, 10.0), 3, 3)
        p.setFont(_font(self.font(), theme.FONT_PX["caption"], True))
        p.setPen(QColor(t.text))
        scale = QRectF(left, 14.0, width, 14.0)
        for align, words in ((Qt.AlignmentFlag.AlignLeft, "-1"), (Qt.AlignmentFlag.AlignHCenter, "0"), (Qt.AlignmentFlag.AlignRight, "+1")):
            p.drawText(scale, align | Qt.AlignmentFlag.AlignVCenter, words)
        p.setFont(_font(self.font(), theme.FONT_PX["caption"]))
        p.setPen(QColor(t.text_dim))
        step = min(15.0, (corner.height() - 30.0) / len(self.legend_lines()))
        for i, words in enumerate(self.legend_lines()):
            _elided(p, QRectF(left, 29.0 + i * step, corner.width() - 10.0, step), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, words)
        p.restore()


class MatrixView(QWidget):
    """The overview: the measurements down the side and along the top; the cell of a row and a column is coloured and numbered with the median of the
    people's rank correlations (study_stats.PairSummary)."""

    cellClicked = Signal(str, str)

    def __init__(self, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.canvas = _MatrixCanvas(self, thememgr)
        self.area = _scroll_area(self, self.canvas)
        for bar in (self.area.horizontalScrollBar(), self.area.verticalScrollBar()):
            bar.valueChanged.connect(self._scrolled)
        self.setFocusProxy(self.canvas)
        self.setMinimumSize(320, MIN_PICTURE_H)

    def set_data(self, variables: list, summaries: dict, lag_min: int = 0, shared: frozenset = frozenset()) -> None:
        """`variables`: [Variable] in the order of the rows and columns; `summaries`: {(row column, column column): PairSummary}; `shared`: the columns whose
        values several of the people have in common (the tool tip of their cells says so)."""
        self.canvas.set_data(variables, summaries, lag_min, shared)
        self._relayout()

    def set_dimmed(self, dimmed: bool) -> None:
        self.canvas.set_dimmed(dimmed)

    def _scrolled(self, _value: int) -> None:
        self.canvas.update()                                                 # all of it: the names do not move with the cells

    def _relayout(self) -> None:
        bar = _bar_width(self)
        self.canvas.relayout(max(1, self.area.width() - bar), max(1, self.area.height()), bar)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self.area.setGeometry(self.rect())
        self._relayout()

    def sizeHint(self) -> QSize:
        return QSize(700, 420)


# ------------------------------------------------------------------------------------------------------------------ one participant over time
class LinesView(_Canvas):
    """Two pictures over one local time axis: the first value above, the second below. The walk is shaded; where a value is missing the line stops."""

    minuteClicked = Signal(str, object)
    HEAD, TITLE, GAP, AXIS, SIDE = 20, 24, 6, 20, 12

    def __init__(self, thememgr=None, parent: QWidget | None = None):
        super().__init__(thememgr, parent)
        self.canvas = self
        self.pid = ""
        self.minutes: list = []                       # [(minute_s, first value or None, second value or None, in the walk)] in time order
        self.a = self.b = Variable("", "")
        self.clock = LocalClock("UTC")
        self.mark_outside = False                     # draw the minutes outside the walk grey (they are not used in the numbers)
        self.ranges = [(0.0, 1.0), (0.0, 1.0)]
        self._at: dict = {}                           # minute -> its place in `minutes`
        self._starts: list = []
        self._room = None                             # (what it was worked out for, the room left of the pictures)
        self.setMinimumSize(360, MIN_PICTURE_H)
        self.setAccessibleName("One participant over time")

    def set_data(self, pid: str, minutes: list, a: Variable, b: Variable, clock: LocalClock, mark_outside: bool = False) -> None:
        self.pid, self.minutes, self.a, self.b, self.clock, self.mark_outside = pid, list(minutes), a, b, clock, mark_outside
        self.ranges = [value_range(m[k] for m in self.minutes if m[k] is not None) for k in (1, 2)]
        self._at = {m[0]: i for i, m in enumerate(self.minutes)}
        self._starts = [m[0] for m in self.minutes]
        self._room = None
        self.forget_marks()
        self.setAccessibleDescription(f"{pid}: {a.title} above, {b.title} below, {minutes_words(len(self.minutes))}.")
        self.update()

    # ---- places
    def _span(self) -> tuple:
        return (float(self.minutes[0][0]), float(self.minutes[-1][0] + 60)) if self.minutes else (0.0, 60.0)

    def _panel_h(self) -> float:
        return max(20.0, (self.height() - self.HEAD - 2 * self.TITLE - self.GAP - self.AXIS) / 2.0)

    def _left(self) -> float:
        height = self._panel_h()
        if self._room is None or self._room[0] != height:
            fm = QFontMetrics(_font(self.font(), theme.FONT_PX["caption"]))
            self._room = (height, max(_label_room(fm, span, height) for span in self.ranges) + self.SIDE / 2.0)
        return self._room[1]

    def plot_rect(self, k: int) -> QRectF:
        """The picture of the first (k = 0) or the second value."""
        height, left = self._panel_h(), self._left()
        top = self.HEAD + self.TITLE + k * (height + self.GAP + self.TITLE)
        return QRectF(left, top, max(1.0, self.width() - left - self.SIDE), height)

    def x_of(self, t: float) -> float:
        plot = self.plot_rect(0)
        return _Scale(self._span(), plot.left(), plot.right()).pos(t)

    def point_pos(self, k: int, minute_s: int):
        """Where the value of a minute is drawn (in the middle of its minute); None when it is missing."""
        i = self._at.get(minute_s)
        if i is None or self.minutes[i][k + 1] is None:
            return None
        plot = self.plot_rect(k)
        return QPointF(self.x_of(minute_s + 30), _Scale(self.ranges[k], plot.bottom(), plot.top()).pos(self.minutes[i][k + 1]))

    def segments(self, k: int) -> list:
        """The unbroken pieces of line k: [[minute_s, ...], ...]. A piece ends where a value or a minute is missing."""
        out: list = []
        previous = None
        for minute in self.minutes:
            if minute[k + 1] is None:
                previous = None
                continue
            if previous is None or minute[0] - previous != 60:
                out.append([])
            out[-1].append(minute[0])
            previous = minute[0]
        return out

    def walk_spans(self) -> list:
        """[(start, end), ...] of the stretches of walk minutes."""
        out: list = []
        for minute, _a, _b, walk in self.minutes:
            if not walk:
                continue
            if out and out[-1][1] == minute:
                out[-1][1] = minute + 60
            else:
                out.append([minute, minute + 60])
        return [tuple(span) for span in out]

    def minute_at(self, x: float):
        """The minute whose middle is nearest to x."""
        if not self._starts:
            return None
        plot = self.plot_rect(0)
        start = _Scale((plot.left(), plot.right()), *self._span()).pos(x) - 30.0            # the start of a minute whose middle is at x
        i = bisect_left(self._starts, start)
        return min(self._starts[max(0, i - 1):i + 1], key=lambda minute: abs(minute - start))

    def hit(self, x: float, y: float):
        if not self.minutes:
            return None
        top, bottom = self.plot_rect(0), self.plot_rect(1)
        if not (top.left() - 6.0 <= x <= top.right() + 6.0 and top.top() <= y <= bottom.bottom()):
            return None
        return self.minute_at(x)

    # ---- words and keys
    def tip_lines(self, key) -> list:
        _minute, a, b, walk = self.minutes[self._at[key]]
        where = "in the walk" if walk else "outside the walk"
        return [f"{self.pid}, {self.clock.hhmm(key)} ({where})", f"{self.a.label}: {value_text(self.a, a)}",
                f"{self.b.label}: {value_text(self.b, b)}", "Click to show this moment."]

    def anchor(self, key) -> QPointF:
        return self.point_pos(0, key) or self.point_pos(1, key) or QPointF(self.x_of(key + 30), self.plot_rect(0).center().y())

    def first_key(self):
        return self.minutes[0][0] if self.minutes else None

    def step(self, key, pressed):
        moves = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1, Qt.Key.Key_PageUp: -10, Qt.Key.Key_PageDown: 10}
        i = self._at[key]
        i = 0 if pressed == Qt.Key.Key_Home else len(self.minutes) - 1 if pressed == Qt.Key.Key_End else i + moves[pressed]
        return self.minutes[max(0, min(len(self.minutes) - 1, i))][0]

    def activate(self, key) -> None:
        self.minuteClicked.emit(self.pid, key)

    def hover_changed(self) -> None:
        self.update()

    def legend_text(self) -> str:
        zone = "UTC times" if self.clock.zone == "UTC" else "local time"
        day = f"{self.clock.full_day(self.minutes[0][0])}, {zone}.  " if self.minutes else ""
        grey = "  Grey line: outside the walk, not used in the numbers." if self.mark_outside else ""
        return f"{day}Shaded: the walk.  A gap: no value.{grey}"

    # ---- painting
    def draw(self, p: QPainter, t: theme.Tokens) -> None:
        caption, bold = _font(self.font(), theme.FONT_PX["caption"]), _font(self.font(), theme.FONT_PX["small"], True)
        p.setFont(caption)
        p.setPen(QColor(t.text_dim))
        _elided(p, QRectF(8, 2, self.width() - 16, self.HEAD - 4), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.legend_text())
        span = self._span()
        for k, variable in enumerate((self.a, self.b)):
            plot = self.plot_rect(k)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(*theme.with_alpha(t.accent, 0.15)))
            for start, end in self.walk_spans():
                p.drawRect(QRectF(self.x_of(start), plot.top(), self.x_of(end) - self.x_of(start), plot.height()))
            p.setFont(bold)
            p.setPen(QColor(t.text))
            _elided(p, QRectF(8, plot.top() - self.TITLE, self.width() - 16, self.TITLE - 8),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, variable.title)
            p.setFont(caption)
            _draw_y_axis(p, t, plot, self.ranges[k])
            self._draw_time_grid(p, t, plot, span, k == 1)
            p.setPen(QPen(QColor(t.border_strong), 1))
            p.drawLine(plot.bottomLeft(), plot.bottomRight())
            p.drawLine(plot.topLeft(), plot.bottomLeft())
            if not any(m[k + 1] is not None for m in self.minutes):
                p.setPen(QColor(t.text_dim))
                p.drawText(plot, Qt.AlignmentFlag.AlignCenter, "no value in these minutes")
            self._draw_line(p, t, k)
        for key in (self.marker if self.hasFocus() else None, self.hover):
            if key is None or key not in self._at:
                continue
            x = self.x_of(key + 30)
            p.setPen(QPen(QColor(t.text_dim), 1))
            for k in (0, 1):
                plot = self.plot_rect(k)
                p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
                at = self.point_pos(k, key)
                if at is not None:
                    _marked(p, at, t)

    def time_ticks(self) -> list:
        """[(instant, "HH:MM")] of the time axis."""
        v0, v1 = self._span()
        step = tick_step(v1 - v0, _tick_count(self.plot_rect(0).width(), 64, 40))
        return [(when, self.clock.hhmm(when)) for when in tick_times(self.clock, v0, v1, step)]

    def _draw_time_grid(self, p: QPainter, t: theme.Tokens, plot: QRectF, span: tuple, labels: bool) -> None:
        fm = QFontMetrics(p.font())
        last = -1e9
        for when, label in self.time_ticks():
            x = self.x_of(when)
            p.setPen(QPen(QColor(t.grid), 1))
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            w = fm.horizontalAdvance(label) + 2.0
            left = min(max(x - w / 2.0, plot.left() - 10.0), self.width() - w - 1.0)
            if labels and left > last + 8.0:
                p.setPen(QColor(t.text_dim))
                p.drawText(QRectF(left, plot.bottom() + 2.0, w, 15.0), Qt.AlignmentFlag.AlignCenter, label)
                last = left + w

    def _draw_line(self, p: QPainter, t: theme.Tokens, k: int) -> None:
        counted = {m[0]: (not self.mark_outside) or m[3] for m in self.minutes}
        colours = {True: QColor(t.series[0]), False: QColor(_quiet(t))}
        parts: dict = {True: [], False: []}
        dots: list = []
        wide = self.x_of(60) - self.x_of(0) >= 14.0                    # room for a dot on every minute
        for piece in self.segments(k):
            places = [self.point_pos(k, minute) for minute in piece]
            for (first, second), (a, b) in zip(zip(piece, piece[1:]), zip(places, places[1:])):
                parts[counted[first] and counted[second]].append((a, b))
            if len(piece) == 1 or wide:
                dots += [(at, counted[minute], 3.5 if len(piece) == 1 else 2.5) for minute, at in zip(piece, places)]
        for use in (False, True):
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(colours[use], 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            for a, b in parts[use]:                      # one by one: a path of very many pieces takes far longer to draw
                p.drawLine(a, b)
        p.setPen(Qt.PenStyle.NoPen)
        for at, use, radius in dots:
            p.setBrush(colours[use])
            p.drawEllipse(at, radius, radius)

    def sizeHint(self) -> QSize:
        return QSize(860, 420)
