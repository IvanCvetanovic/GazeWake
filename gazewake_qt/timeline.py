"""The signals timeline: a custom painted widget with a time ruler, stacked signal tracks, lanes for fixations, saccades and blinks as coloured bars, a playhead,
and these gestures:

    left button, click or drag        scrub: the playhead (and the video) goes to the pointer's time
    mouse wheel                       zoom in or out about the pointer
    Shift + wheel, or a sideways wheel  pan
    middle or right button drag, or Shift + left drag   pan
    double click                      show the whole recording again
    hover                             a hairline with its time; the tool tip names the fixation, saccade, blink or event under the pointer

How it is drawn (the guarantee is a count, not a time: a redraw reads at most one entry per pixel column per track, however long the recording is):

* PER PIXEL COLUMN. A signal is drawn from its `scale.Pyramid` (built once, on the loader's worker thread): the window is covered by bins of one level, at most one per
  pixel column, each with its minimum, maximum and mean. A bin is a one-pixel-wide bar from its minimum to its maximum with the mean as a thin line through the bars; an
  empty bin is a gap and stays a gap (a line is not drawn across it). When the window holds no more samples than columns, the samples themselves are drawn as a line
  (with dots when far zoomed in). Either way a redraw reads at most one entry per pixel column per track (`last_touched` against `last_columns`), whatever the length of
  the recording.
* THREE LAYERS. The ruler, grid, tracks and lanes are drawn into a picture that is THREE windows wide (the visible window and one more on each side) and blitted
  to the screen with an offset; the gutter (names and band backgrounds) is a second picture; each new video frame only draws the playhead and the readouts on top.
  Panning and zooming out of the playhead's page inside the wide picture draw nothing (`blits`); when the view gets near the edge of the wide picture a new one is built in
  the next turn of the event loop, centred on the view (`deferred_builds`), so that the page that comes next is already there when the playhead reaches the end of
  the window, and playing is not held up by a redraw. A build inside a paint (`sync_builds`) happens only when the view has left the wide picture or the zoom,
  the size, the shown tracks or the theme changed.
* Counters for the tests: `layers_built`, `sync_builds`, `deferred_builds`, `blits`, `columns_drawn` (bins and intervals drawn so far), `last_touched`, `last_columns`,
  `last_layer_ms`, `last_paint_ms`.
"""
from __future__ import annotations

import bisect
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from . import theme
from .controller import INTERVAL_KEYS
from .scale import MIN_SPAN_MS, break_runs, format_time, interval_range, nice_step, pan_view, split_runs, visible_points, zoom_about

__all__ = ["TimelineView", "draw_track", "GUTTER", "RULER_H", "LANE_H", "WIDE_FACTOR"]

GUTTER, RIGHT_PAD, RULER_H, LANE_H, ROW_GAP, MIN_TRACK_H, MAX_TRACK_H, BOTTOM_PAD = 180, 14, 30, 22, 6, 50, 150, 8
LANE_LABELS = {"fixations": "Fixations", "saccades": "Saccades", "blinks": "Blinks"}
WIDE_FACTOR = 3                                       # the cached picture is this many windows wide (one more on each side of the visible one)
RECENTER_FRACTION = 0.3                               # a new wide picture is built when the view is within this part of a window of the edge of the cached one


def _font(base: QFont, px: int, bold: bool = False) -> QFont:
    f = QFont(base)
    f.setPixelSize(px)
    f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return f


def _line_pen(p: QPainter, colour: QColor, width: float) -> QPen:
    """A cosmetic pen (`width` logical pixels wide on any screen scale) with flat caps and bevel joins: thousands of round joins in one polyline cost most of a second."""
    pen = QPen(colour, width * max(1.0, p.device().devicePixelRatioF()), Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.BevelJoin)
    pen.setCosmetic(True)
    return pen


def draw_track(p: QPainter, td, x0: float, y0: float, w: float, h: float, v0: float, v1: float, colour: QColor, stats: dict | None = None) -> tuple[str, int]:
    """Draw one signal into the rectangle (x0, y0, w, h) for the time window [v0, v1]. Returns ('line' or 'envelope', entries read): the number of samples
    (line) or of pyramid bins (envelope) that the drawing read, never more than the number of pixel columns `int(w)`. `stats` (a dict, optional) gets 'columns' (int(w))
    and 'touched'. Few samples (no more than columns): the samples as a polyline, broken at gaps, with dots when far zoomed in. Otherwise one bar per bin from its
    minimum to its maximum with the mean as a line through them, broken where the empty bins add up to a gap."""
    ncols = max(1, int(w))
    if stats is not None:
        stats["columns"], stats["touched"] = ncols, 0
    if len(td) == 0 or w <= 2 or v1 <= v0:
        return "line", 0
    inset = 5.0
    top, height = y0 + inset, max(1.0, h - 2 * inset)
    vlo, vhi = td.lo, td.hi
    k = height / (vhi - vlo)
    scale_x = w / (v1 - v0)

    def y_of(v: float) -> float:
        return top + height - (min(max(v, vlo), vhi) - vlo) * k

    def x_of(ms: float) -> float:
        return x0 + (ms - v0) * scale_x

    n_in = bisect.bisect_right(td.t, v1) - bisect.bisect_left(td.t, v0)
    p.save()
    p.setClipRect(QRectF(x0, y0, w, h))
    if n_in + 2 > ncols:                                                  # more samples than columns: bins
        cols = td.pyramid.columns(v0, v1, ncols)
        fill = QColor(colour)
        fill.setAlphaF(0.34)
        bars = []
        runs = break_runs(cols.entries, cols.width_ms, td.gap_ms)
        for run in runs:
            for kbin, lo, hi, _mean, _count in run:
                xa = x_of(kbin * cols.width_ms)
                xb = x_of((kbin + 1) * cols.width_ms)
                ya, yb = y_of(hi), y_of(lo)
                bars.append(QRectF(xa, ya, max(1.0, xb - xa), max(1.0, yb - ya)))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.drawRects(bars)                                                 # one bar per bin: a column that has samples is never blank
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(_line_pen(p, colour, 1.0))
        for run in runs:
            poly = QPolygonF([QPointF(x_of((e[0] + 0.5) * cols.width_ms), y_of(e[3])) for e in run])
            if poly.size() == 1:
                p.drawPoint(poly.at(0))
            else:
                p.drawPolyline(poly)
        p.restore()
        if stats is not None:
            stats["touched"] = cols.touched
        return "envelope", cols.touched
    ts, vs = visible_points(td.t, td.v, v0, v1)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(_line_pen(p, colour, 1.5))
    for a, b in split_runs(ts, td.gap_ms):
        if b - a == 1:
            p.drawPoint(QPointF(x_of(ts[a]), y_of(vs[a])))
            continue
        p.drawPolyline(QPolygonF([QPointF(x_of(ts[i]), y_of(vs[i])) for i in range(a, b)]))
    if w / max(len(ts), 1) > 7.0:                                 # far enough in to show the samples themselves: one call, round dots made by a thick round-capped pen
        dots = _line_pen(p, colour, 4.4)
        dots.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(dots)
        p.drawPoints(QPolygonF([QPointF(x_of(t), y_of(v)) for t, v in zip(ts, vs)]))
    p.restore()
    if stats is not None:
        stats["touched"] = len(ts)
    return "line", len(ts)


class _Wide:
    """The picture of the ruler, grid, tracks and lanes for the time range [t0, t0 + width / ppm]: `pm` is `width` logical pixels wide, `ppm` pixels per millisecond."""
    __slots__ = ("pm", "t0", "t1", "ppm", "key", "cols", "touched")

    def __init__(self, pm: QPixmap, t0: float, t1: float, ppm: float, key, cols: int, touched: int):
        self.pm, self.t0, self.t1, self.ppm, self.key, self.cols, self.touched = pm, t0, t1, ppm, key, cols, touched


class TimelineView(QWidget):
    def __init__(self, controller, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctl = controller
        self.v0, self.v1 = 0.0, max(controller.duration_ms, 1.0)
        self.hover_x: float | None = None
        self.drag: str | None = None
        self._pan_start = (0.0, 0.0, 0.0)
        self._static: QPixmap | None = None
        self._static_key = None
        self._wide: _Wide | None = None
        self._recenter_scheduled = False
        self.last_layer_ms = 0.0
        self.last_paint_ms = 0.0
        self.layers_built = 0
        self.sync_builds = 0
        self.deferred_builds = 0
        self.blits = 0
        self.columns_drawn = 0
        self.last_touched = 0
        self.last_columns = 0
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

    def invalidate_layer(self) -> None:
        """Throw the cached pictures away (the next paint draws everything again)."""
        self._static = self._wide = None
        self._static_key = None

    # ---- what the cached pictures depend on
    def _rows_key(self):
        return tuple((kind, key, round(y, 2), round(h, 2)) for kind, key, y, h in self.rows())

    def _base_key(self):
        """Everything but the place of the view: when it is the same and the view is inside the wide picture, nothing needs drawing."""
        return (self.width(), self.height(), round(self.devicePixelRatioF(), 3), theme.current().name, self._rows_key(), len(self.ctl.tracks))

    @staticmethod
    def _same_scale(a: float, b: float) -> bool:
        return abs(a - b) <= 1e-9 * max(abs(a), abs(b), 1e-12)

    def _covers(self, wide: _Wide | None, key, ppm: float, v0: float, v1: float) -> bool:
        return wide is not None and wide.key == key and self._same_scale(wide.ppm, ppm) and wide.t0 <= v0 and v1 <= wide.t1

    def _near_edge(self, wide: _Wide, v0: float, v1: float) -> bool:
        margin = RECENTER_FRACTION * (v1 - v0)
        return v0 - wide.t0 < margin or wide.t1 - v1 < margin

    # ---- the static picture: the panel, the bands, the names in the gutter
    def _build_static(self) -> QPixmap:
        dpr = self.devicePixelRatioF()
        pm = QPixmap(round(self.width() * dpr), round(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = theme.current()
        p.fillRect(QRectF(0, 0, self.width(), self.height()), QColor(t.panel))
        x0, w = self.plot_x0(), self.plot_w()
        base = self.font()
        for kind, key, y, h in self.rows():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t.sunken))
            p.drawRoundedRect(QRectF(x0, y, w, h), theme.RADIUS["s"], theme.RADIUS["s"])
            if kind == "track":
                idx = [d.id for d in self.ctl.tracks].index(key)
                td, colour = self.ctl.tracks[idx], QColor(t.series[idx % len(t.series)])
                self._label(p, t, y, td.label, colour, base, two_lines=True)
            else:
                colour = QColor({"fixations": t.lane_fixation, "saccades": t.lane_saccade, "blinks": t.lane_blink}[key])
                self._label(p, t, y, LANE_LABELS[key], colour, base, two_lines=False, h=h)
        p.end()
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

    # ---- the wide picture: ruler, grid, tracks, lanes for a range three windows wide
    def _build_wide(self, v0: float, v1: float) -> _Wide:
        t_start = time.perf_counter()
        span, pw = v1 - v0, self.plot_w()
        ppm = pw / span
        t0, t1 = v0 - (WIDE_FACTOR // 2) * span, v0 + (WIDE_FACTOR - WIDE_FACTOR // 2) * span
        wide_w = pw * WIDE_FACTOR
        dpr = self.devicePixelRatioF()
        pm = QPixmap(round(wide_w * dpr), round(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = theme.current()
        self._paint_ruler(p, t, t0, t1, ppm, wide_w)
        columns = touched = bars = 0
        for kind, key, y, h in self.rows():
            self._paint_grid(p, t, y, h, t0, t1, ppm)
            if kind == "track":
                idx = [d.id for d in self.ctl.tracks].index(key)
                td, colour = self.ctl.tracks[idx], QColor(t.series[idx % len(t.series)])
                st: dict = {}
                draw_track(p, td, 0.0, y, wide_w, h, t0, t1, colour, st)
                columns += st["columns"]
                touched += st["touched"]
            else:
                colour = QColor({"fixations": t.lane_fixation, "saccades": t.lane_saccade, "blinks": t.lane_blink}[key])
                bars += self._paint_lane(p, key, y, h, colour, t0, t1, ppm)
        p.end()
        self.last_layer_ms = (time.perf_counter() - t_start) * 1000.0
        self.layers_built += 1
        self.columns_drawn += touched + bars
        self.last_touched, self.last_columns = touched, columns
        return _Wide(pm, t0, t1, ppm, self._base_key(), columns, touched)

    def _paint_grid(self, p: QPainter, t: theme.Tokens, y: float, h: float, t0: float, t1: float, ppm: float) -> None:
        step = nice_step(self.v1 - self.v0, max(2, int(self.plot_w() // 110)))
        p.setPen(QPen(QColor(t.grid), 1))
        k = int(t0 // step) + (0 if t0 % step == 0 else 1)
        while k * step <= t1:
            x = round((k * step - t0) * ppm) + 0.5
            p.drawLine(QPointF(x, y + 1), QPointF(x, y + h - 1))
            k += 1

    def _paint_ruler(self, p: QPainter, t: theme.Tokens, t0: float, t1: float, ppm: float, wide_w: float) -> None:
        step = nice_step(self.v1 - self.v0, max(2, int(self.plot_w() // 110)))
        decimals = 0 if step >= 1000 else (1 if step >= 100 else (2 if step >= 10 else 3))
        f = _font(self.font(), theme.FONT_PX["caption"])
        p.setFont(f)
        fm = QFontMetrics(f)
        p.setPen(QPen(QColor(t.border_strong), 1))
        p.drawLine(QPointF(0, RULER_H - 3.5), QPointF(wide_w, RULER_H - 3.5))
        k = int(t0 // step) + (0 if t0 % step == 0 else 1)
        while k * step <= t1:
            ms = k * step
            x = round((ms - t0) * ppm) + 0.5
            p.setPen(QPen(QColor(t.border_strong), 1))
            p.drawLine(QPointF(x, RULER_H - 9), QPointF(x, RULER_H - 3.5))
            p.setPen(QColor(t.text_dim))
            p.drawText(QPointF(x + 4, RULER_H - 12 + fm.ascent() / 2.0 - 1), format_time(ms, decimals))
            k += 1
        for e in self.ctl.rec.events:                                  # events as small diamonds on the ruler
            if t0 <= e["t_ms"] <= t1:
                x = (e["t_ms"] - t0) * ppm
                d = QPainterPath()
                d.moveTo(x, RULER_H - 11)
                d.lineTo(x + 4, RULER_H - 7)
                d.lineTo(x, RULER_H - 3)
                d.lineTo(x - 4, RULER_H - 7)
                d.closeSubpath()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(t.series[3]))
                p.drawPath(d)

    def _paint_lane(self, p: QPainter, key: str, y: float, h: float, colour: QColor, t0: float, t1: float, ppm: float) -> int:
        """The intervals of a lane as bars. An interval narrower than 1.5 px is drawn 1.5 px wide, and the intervals that start inside it are skipped by a jump (a
        search, not a loop), so that at most one bar per 1.5 px column is drawn however many tiny intervals there are. Returns the number of bars."""
        iv = getattr(self.ctl.rec, key)
        starts, ends = iv.t0_ms, iv.t1_ms
        a, b = interval_range(starts, ends, t0, t1)
        p.setPen(Qt.PenStyle.NoPen)
        c = QColor(colour)
        c.setAlphaF(0.92)
        p.setBrush(c)
        i, drawn = a, 0
        while i < b:
            x1, x2 = (starts[i] - t0) * ppm, (ends[i] - t0) * ppm
            if x2 - x1 < 1.5:
                x2 = x1 + 1.5
                p.drawRect(QRectF(x1, y + 4, x2 - x1, h - 8))
                i = max(i + 1, bisect.bisect_left(starts, t0 + x2 / ppm, i + 1, b))
            else:
                p.drawRoundedRect(QRectF(x1, y + 4, x2 - x1, h - 8), 2.0, 2.0)
                i += 1
            drawn += 1
        return drawn

    # ---- painting
    def _ensure_static(self) -> QPixmap:
        key = (self.width(), self.height(), round(self.devicePixelRatioF(), 3), theme.current().name, self._rows_key(), len(self.ctl.tracks))
        if self._static is None or key != self._static_key:
            self._static, self._static_key = self._build_static(), key
        return self._static

    def _ensure_wide(self, sync: bool) -> _Wide:
        v0, v1 = self.v0, self.v1
        ppm = self.plot_w() / (v1 - v0)
        key = self._base_key()
        if not self._covers(self._wide, key, ppm, v0, v1):
            self._wide = self._build_wide(v0, v1)
            if sync:
                self.sync_builds += 1
            else:
                self.deferred_builds += 1
        elif self._near_edge(self._wide, v0, v1) and not self._recenter_scheduled and sync:
            self._recenter_scheduled = True
            QTimer.singleShot(0, self._recenter)                           # not inside this paint: the next turn of the event loop
        return self._wide

    def _recenter(self) -> None:
        self._recenter_scheduled = False
        if not self.isVisible():
            return
        ppm = self.plot_w() / (self.v1 - self.v0)
        if self._wide is not None and self._covers(self._wide, self._base_key(), ppm, self.v0, self.v1) and self._near_edge(self._wide, self.v0, self.v1):
            self._wide = self._build_wide(self.v0, self.v1)
            self.deferred_builds += 1

    def paintEvent(self, _event) -> None:
        t_start = time.perf_counter()
        static = self._ensure_static()
        built = self.layers_built
        wide = self._ensure_wide(sync=True)
        if self.layers_built == built:
            self.blits += 1
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.drawPixmap(0, 0, static)
        dpr = self.devicePixelRatioF()
        pw = self.plot_w()
        sx = round((self.v0 - wide.t0) * wide.ppm * dpr)                    # whole device pixels: the picture is never resampled
        p.drawPixmap(QPointF(self.plot_x0(), 0.0), wide.pm, QRectF(sx, 0, round(pw * dpr), wide.pm.height()))
        self._paint_overlay(p, t)
        p.end()
        self.last_paint_ms = (time.perf_counter() - t_start) * 1000.0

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
