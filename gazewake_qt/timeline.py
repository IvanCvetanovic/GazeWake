"""The signals timeline: a custom painted widget with a time ruler, stacked signal tracks, lanes for fixations, saccades and blinks as coloured bars, a playhead,
and these gestures:

    left button, click or drag        scrub: the playhead (and the video) goes to the pointer's time
    mouse wheel                       zoom in or out about the pointer
    Shift + wheel, or a sideways wheel  pan
    middle or right button drag, or Shift + left drag   pan
    double click                      show the whole recording again
    hover                             a hairline with its time; the tool tip names the fixation, saccade, blink or event under the pointer

Speed: the tracks, lanes, grid and ruler are drawn once into a cached picture (`_layer`), which is rebuilt only when the zoom, the pan, the size, the shown tracks
or the theme change; each new video frame only repaints the playhead and the readouts on top of that picture. Tracks are decimated to one (min, max) pair per pixel
column (`scale.column_minmax`), so minutes of 200 Hz data cost milliseconds. `last_layer_ms` and `last_paint_ms` hold the measured times.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from . import theme
from .controller import INTERVAL_KEYS
from .scale import MIN_SPAN_MS, column_minmax, format_time, interval_range, nice_step, pan_view, split_runs, visible_points, zoom_about

__all__ = ["TimelineView", "draw_track", "GUTTER", "RULER_H", "LANE_H"]

GUTTER, RIGHT_PAD, RULER_H, LANE_H, ROW_GAP, MIN_TRACK_H, MAX_TRACK_H, BOTTOM_PAD = 180, 14, 30, 22, 6, 50, 150, 8
LANE_LABELS = {"fixations": "Fixations", "saccades": "Saccades", "blinks": "Blinks"}


def _font(base: QFont, px: int, bold: bool = False) -> QFont:
    f = QFont(base)
    f.setPixelSize(px)
    f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return f


def draw_track(p: QPainter, td, x0: float, y0: float, w: float, h: float, v0: float, v1: float, colour: QColor) -> tuple[str, int]:
    """Draw one signal into the rectangle (x0, y0, w, h) for the time window [v0, v1]. Returns ('line' or 'envelope', number of points drawn). Few samples per
    pixel: a polyline (with dots when zoomed far in), broken at gaps. Many: an envelope of one (min, max) pair per pixel column."""
    if len(td) == 0 or w <= 2 or v1 <= v0:
        return "line", 0
    inset = 5.0
    top, height = y0 + inset, max(1.0, h - 2 * inset)
    vlo, vhi = td.lo, td.hi
    k = height / (vhi - vlo)

    def y_of(v: float) -> float:
        return top + height - (min(max(v, vlo), vhi) - vlo) * k

    def x_of(ms: float) -> float:
        return x0 + (ms - v0) / (v1 - v0) * w

    p.save()
    p.setClipRect(QRectF(x0, y0, w, h))
    first, last = td.t[0], td.t[-1]
    inside = (min(last, v1) - max(first, v0)) / max(td.gap_ms / 4.0, 1e-9)       # about how many samples lie in the window
    pen = QPen(colour, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    fill = QColor(colour)
    fill.setAlphaF(0.30)
    if inside > 2.0 * w:
        cols = column_minmax(td.t, td.v, v0, v1, int(w))
        step = w / int(w)
        drawn = 0
        runs, cur = [], []
        for c in cols:
            if cur and c[0] != cur[-1][0] + 1:
                runs.append(cur)
                cur = []
            cur.append(c)
        if cur:
            runs.append(cur)
        p.setPen(QPen(colour, 1.0))
        p.setBrush(fill)
        for run in runs:
            path = QPainterPath()
            path.moveTo(x0 + (run[0][0] + 0.5) * step, y_of(run[0][2]))
            for c, lo, hi in run:
                path.lineTo(x0 + (c + 0.5) * step, y_of(hi))
            for c, lo, hi in reversed(run):
                path.lineTo(x0 + (c + 0.5) * step, y_of(lo))
            path.closeSubpath()
            p.drawPath(path)
            drawn += len(run) * 2
        p.restore()
        return "envelope", drawn
    ts, vs = visible_points(td.t, td.v, v0, v1)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(pen)
    for a, b in split_runs(ts, td.gap_ms):
        if b - a == 1:
            p.drawPoint(QPointF(x_of(ts[a]), y_of(vs[a])))
            continue
        path = QPainterPath()
        path.moveTo(x_of(ts[a]), y_of(vs[a]))
        for i in range(a + 1, b):
            path.lineTo(x_of(ts[i]), y_of(vs[i]))
        p.drawPath(path)
    if w / max(len(ts), 1) > 7.0:                                 # far enough in to show the samples themselves
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        for t, v in zip(ts, vs):
            p.drawEllipse(QPointF(x_of(t), y_of(v)), 2.2, 2.2)
    p.restore()
    return "line", len(ts)


class TimelineView(QWidget):
    def __init__(self, controller, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctl = controller
        self.v0, self.v1 = 0.0, max(controller.duration_ms, 1.0)
        self.hover_x: float | None = None
        self.drag: str | None = None
        self._pan_start = (0.0, 0.0, 0.0)
        self._layer: QPixmap | None = None
        self._layer_key = None
        self.last_layer_ms = 0.0
        self.last_paint_ms = 0.0
        self.layers_built = 0
        self.setMouseTracking(True)
        self.setMinimumSize(360, 150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        controller.positionChanged.connect(self.on_position)
        controller.visibleChanged.connect(self.update)
        if thememgr is not None:
            thememgr.changed.connect(self.update)

    # ---- geometry
    @property
    def lo(self) -> float:
        return 0.0

    @property
    def hi(self) -> float:
        return max(self.ctl.duration_ms, 1.0)

    def plot_x0(self) -> float:
        return float(GUTTER)

    def plot_w(self) -> float:
        return max(10.0, self.width() - GUTTER - RIGHT_PAD)

    def x_at(self, ms: float) -> float:
        return self.plot_x0() + (ms - self.v0) / (self.v1 - self.v0) * self.plot_w()

    def time_at(self, x: float) -> float:
        return self.v0 + (x - self.plot_x0()) / self.plot_w() * (self.v1 - self.v0)

    def shown_tracks(self) -> list:
        return [td for td in self.ctl.tracks if self.ctl.is_visible(td.id)]

    def shown_lanes(self) -> list:
        return [k for k in INTERVAL_KEYS if self.ctl.is_visible(k)]

    def rows(self) -> list:
        """[(kind, key, y, height), ...] top to bottom below the ruler: tracks share the height that the lanes leave."""
        tracks, lanes = self.shown_tracks(), self.shown_lanes()
        avail = self.height() - RULER_H - BOTTOM_PAD - len(lanes) * (LANE_H + ROW_GAP)
        out, y = [], float(RULER_H)
        if tracks:
            th = max(MIN_TRACK_H, min(MAX_TRACK_H, avail / len(tracks) - ROW_GAP))
            for td in tracks:
                out.append(("track", td.id, y, th))
                y += th + ROW_GAP
        for key in lanes:
            out.append(("lane", key, y, float(LANE_H)))
            y += LANE_H + ROW_GAP
        return out

    def minimumSizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(360, 150)

    # ---- the view window
    def set_view(self, v0: float, v1: float) -> None:
        v0, v1 = pan_view(v0, v1, 0.0, self.lo, self.hi)
        if (v0, v1) != (self.v0, self.v1):
            self.v0, self.v1 = v0, v1
            self.update()

    def reset_view(self) -> None:
        self.set_view(self.lo, self.hi)

    def zoom(self, factor: float, anchor_ms: float | None = None) -> None:
        anchor = self.ctl.playhead_ms if anchor_ms is None else anchor_ms
        self.set_view(*zoom_about(self.v0, self.v1, anchor, factor, self.lo, self.hi))

    def on_position(self, ms: float, _index: int) -> None:
        if self.drag is None and not (self.v0 <= ms <= self.v1) and (self.v1 - self.v0) < (self.hi - self.lo) - 1.0:
            span = self.v1 - self.v0
            self.set_view(ms - 0.1 * span, ms + 0.9 * span)                 # page to the playhead when it leaves the window
        self.update()

    # ---- painting
    def _key(self):
        return (self.width(), self.height(), round(self.devicePixelRatioF(), 3), self.v0, self.v1, tuple(sorted(self.ctl.visible)), theme.current().name,
                len(self.ctl.tracks))

    def _build_layer(self) -> QPixmap:
        t0 = time.perf_counter()
        dpr = self.devicePixelRatioF()
        pm = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = theme.current()
        p.fillRect(QRectF(0, 0, self.width(), self.height()), QColor(t.panel))
        self._paint_ruler(p, t)
        x0, w = self.plot_x0(), self.plot_w()
        base = self.font()
        for kind, key, y, h in self.rows():
            band = QRectF(x0, y, w, h)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t.sunken))
            p.drawRoundedRect(band, theme.RADIUS["s"], theme.RADIUS["s"])
            self._paint_grid(p, t, y, h)
            if kind == "track":
                idx = [d.id for d in self.ctl.tracks].index(key)
                td, colour = self.ctl.tracks[idx], QColor(t.series[idx % len(t.series)])
                draw_track(p, td, x0, y, w, h, self.v0, self.v1, colour)
                self._label(p, t, y, td.label, colour, base, two_lines=True)
            else:
                colour = QColor({"fixations": t.lane_fixation, "saccades": t.lane_saccade, "blinks": t.lane_blink}[key])
                self._paint_lane(p, key, y, h, colour)
                self._label(p, t, y, LANE_LABELS[key], colour, base, two_lines=False, h=h)
        p.end()
        self.last_layer_ms = (time.perf_counter() - t0) * 1000.0
        self.layers_built += 1
        return pm

    def _label(self, p: QPainter, t: theme.Tokens, y: float, text: str, colour: QColor, base: QFont, two_lines: bool, h: float = 0.0) -> None:
        f = _font(base, theme.FONT_PX["small"], bold=True)
        fm = QFontMetrics(f)
        p.setFont(f)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        cy = y + (10.0 if two_lines else h / 2.0)
        p.drawRoundedRect(QRectF(12, cy - 4, 8, 8), 2.5, 2.5)
        p.setPen(QColor(t.text))
        shown = fm.elidedText(text, Qt.TextElideMode.ElideRight, GUTTER - 36)
        p.drawText(QPointF(26, cy + fm.ascent() / 2.0 - 1), shown)

    def _paint_grid(self, p: QPainter, t: theme.Tokens, y: float, h: float) -> None:
        step = nice_step(self.v1 - self.v0, max(2, int(self.plot_w() // 110)))
        p.setPen(QPen(QColor(t.grid), 1))
        k = int(self.v0 // step) + (0 if self.v0 % step == 0 else 1)
        while k * step <= self.v1:
            x = round(self.x_at(k * step)) + 0.5
            p.drawLine(QPointF(x, y + 1), QPointF(x, y + h - 1))
            k += 1

    def _paint_ruler(self, p: QPainter, t: theme.Tokens) -> None:
        span = self.v1 - self.v0
        step = nice_step(span, max(2, int(self.plot_w() // 110)))
        decimals = 0 if step >= 1000 else (1 if step >= 100 else (2 if step >= 10 else 3))
        f = _font(self.font(), theme.FONT_PX["caption"])
        p.setFont(f)
        fm = QFontMetrics(f)
        x0, w = self.plot_x0(), self.plot_w()
        p.setPen(QPen(QColor(t.border_strong), 1))
        p.drawLine(QPointF(x0, RULER_H - 3.5), QPointF(x0 + w, RULER_H - 3.5))
        k = int(self.v0 // step) + (0 if self.v0 % step == 0 else 1)
        while k * step <= self.v1:
            ms = k * step
            x = round(self.x_at(ms)) + 0.5
            p.setPen(QPen(QColor(t.border_strong), 1))
            p.drawLine(QPointF(x, RULER_H - 9), QPointF(x, RULER_H - 3.5))
            p.setPen(QColor(t.text_dim))
            p.drawText(QPointF(x + 4, RULER_H - 12 + fm.ascent() / 2.0 - 1), format_time(ms, decimals))
            k += 1
        for e in self.ctl.rec.events:                                  # events as small diamonds on the ruler
            if self.v0 <= e["t_ms"] <= self.v1:
                x = self.x_at(e["t_ms"])
                d = QPainterPath()
                d.moveTo(x, RULER_H - 11)
                d.lineTo(x + 4, RULER_H - 7)
                d.lineTo(x, RULER_H - 3)
                d.lineTo(x - 4, RULER_H - 7)
                d.closeSubpath()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(t.series[3]))
                p.drawPath(d)

    def _paint_lane(self, p: QPainter, key: str, y: float, h: float, colour: QColor) -> None:
        iv = getattr(self.ctl.rec, key)
        a, b = interval_range(iv.t0_ms, iv.t1_ms, self.v0, self.v1)
        p.setPen(Qt.PenStyle.NoPen)
        c = QColor(colour)
        c.setAlphaF(0.92)
        p.setBrush(c)
        last_right = -1e18
        for i in range(a, b):
            x1, x2 = self.x_at(iv.t0_ms[i]), self.x_at(iv.t1_ms[i])
            narrow = (x2 - x1) < 1.5
            if narrow:
                x2 = x1 + 1.5
                if x1 < last_right:
                    continue
            last_right = max(last_right, x2)
            p.drawRoundedRect(QRectF(x1, y + 4, x2 - x1, h - 8), 2.0, 2.0)

    def paintEvent(self, _event) -> None:
        t0 = time.perf_counter()
        key = self._key()
        if self._layer is None or key != self._layer_key:
            self._layer, self._layer_key = self._build_layer(), key
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.drawPixmap(0, 0, self._layer)
        self._paint_overlay(p, t)
        p.end()
        self.last_paint_ms = (time.perf_counter() - t0) * 1000.0

    def _paint_overlay(self, p: QPainter, t: theme.Tokens) -> None:
        ms = self.ctl.playhead_ms
        base = self.font()
        rows = self.rows()
        f = _font(base, theme.FONT_PX["body"])
        fm = QFontMetrics(f)
        p.setFont(f)
        for kind, key, y, h in rows:                                   # the value under the playhead, in the gutter
            if kind != "track":
                continue
            td = next(d for d in self.ctl.tracks if d.id == key)
            v = td.value_at(ms)
            text = "no value" if v is None else f"{v:,.2f}"
            p.setPen(QColor(t.text if v is not None else t.text_faint))
            p.drawText(QPointF(26, y + 30 + fm.ascent() / 2.0), text)
            if v is not None and td.unit:
                p.setPen(QColor(t.text_dim))
                p.setFont(_font(base, theme.FONT_PX["caption"]))
                p.drawText(QPointF(26 + fm.horizontalAdvance(text) + 5, y + 30 + fm.ascent() / 2.0), td.unit)
                p.setFont(f)
        if self.hover_x is not None and self.plot_x0() <= self.hover_x <= self.plot_x0() + self.plot_w():
            hx = round(self.hover_x) + 0.5
            p.setPen(QPen(QColor(t.text_faint), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(hx, RULER_H - 2), QPointF(hx, self.height() - BOTTOM_PAD + 2))
            if not (self.v0 <= ms <= self.v1) or abs(self.x_at(ms) - self.hover_x) > 64:       # the hover flag would hide the playhead flag when close
                self._flag(p, t, hx, format_time(self.time_at(self.hover_x)), QColor(t.raised), QColor(t.text), QColor(t.border_strong))
        if self.v0 <= ms <= self.v1:
            x = round(self.x_at(ms)) + 0.5
            col = QColor(t.playhead)
            p.setPen(QPen(col, 2))
            p.drawLine(QPointF(x, RULER_H - 3), QPointF(x, self.height() - BOTTOM_PAD + 2))
            self._flag(p, t, x, format_time(ms), col, QColor(t.on_accent), col)

    def _flag(self, p: QPainter, t: theme.Tokens, x: float, text: str, bg: QColor, fg: QColor, line: QColor) -> None:
        f = _font(self.font(), theme.FONT_PX["caption"], bold=True)
        fm = QFontMetrics(f)
        w = fm.horizontalAdvance(text) + 12
        left = min(max(x - w / 2.0, self.plot_x0() - 4), self.width() - w - 2)
        box = QRectF(left, 2, w, RULER_H - 8)            # tall enough to hide the tick label that lies under the flag
        p.setFont(f)
        p.setPen(QPen(line, 1))
        p.setBrush(bg)
        p.drawRoundedRect(box, 4, 4)
        p.setPen(fg)
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    # ---- mouse
    def _seek_x(self, x: float) -> None:
        self.ctl.seek_time(min(max(self.time_at(x), 0.0), self.hi))

    def mousePressEvent(self, ev) -> None:
        x = ev.position().x()
        btn, mods = ev.button(), ev.modifiers()
        if btn == Qt.MouseButton.LeftButton and not (mods & Qt.KeyboardModifier.ShiftModifier):
            if x >= self.plot_x0() - 4:
                self.drag = "scrub"
                self._seek_x(x)
        elif btn in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton) or (btn == Qt.MouseButton.LeftButton and mods & Qt.KeyboardModifier.ShiftModifier):
            self.drag = "pan"
            self._pan_start = (x, self.v0, self.v1)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, ev) -> None:
        x = ev.position().x()
        self.hover_x = x
        if self.drag == "scrub":
            self._seek_x(x)
        elif self.drag == "pan":
            sx, a, b = self._pan_start
            dms = -(x - sx) / self.plot_w() * (b - a)
            self.set_view(*pan_view(a, b, dms, self.lo, self.hi))
        else:
            self._tooltip(ev)
        self.update()

    def mouseReleaseEvent(self, _ev) -> None:
        if self.drag == "pan":
            self.unsetCursor()
        self.drag = None

    def mouseDoubleClickEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton:
            self.reset_view()

    def leaveEvent(self, _ev) -> None:
        self.hover_x = None
        self.update()

    def wheelEvent(self, ev) -> None:
        d = ev.angleDelta()
        x = ev.position().x()
        if d.x() != 0 or (ev.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            notches = (d.x() or d.y()) / 120.0
            self.set_view(*pan_view(self.v0, self.v1, -notches * 0.1 * (self.v1 - self.v0), self.lo, self.hi))
        elif d.y() != 0:
            self.set_view(*zoom_about(self.v0, self.v1, self.time_at(x), 0.8 ** (d.y() / 120.0), self.lo, self.hi))
        ev.accept()

    def _tooltip(self, ev) -> None:
        """Name the lane item or event under the pointer."""
        x, y = ev.position().x(), ev.position().y()
        text = ""
        if x >= self.plot_x0():
            ms = self.time_at(x)
            slack = 4.0 / self.plot_w() * (self.v1 - self.v0)
            for kind, key, ry, rh in self.rows():
                if kind == "lane" and ry <= y <= ry + rh:
                    iv = getattr(self.ctl.rec, key)
                    a, b = interval_range(iv.t0_ms, iv.t1_ms, ms - slack, ms + slack)
                    if b > a:
                        i = a
                        text = f"{LANE_LABELS[key][:-1]} {i + 1} of {len(iv.t0_ms)}: {format_time(iv.t0_ms[i])}, {iv.t1_ms[i] - iv.t0_ms[i]:,.0f} ms"
            if not text and y < RULER_H:
                for e in self.ctl.rec.events:
                    if abs(e["t_ms"] - ms) <= slack:
                        text = f"{e['name']} at {format_time(e['t_ms'])}"
        if text:
            QToolTip.showText(ev.globalPosition().toPoint(), text, self)
        else:
            QToolTip.hideText()
