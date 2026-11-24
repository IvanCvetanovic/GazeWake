"""The signals timeline: a custom painted widget with a time ruler, stacked signal tracks, lanes for fixations, saccades and blinks as coloured bars, a playhead,
and these gestures:

    left button, click or drag        scrub: the playhead (and the video) goes to the pointer's time
    mouse wheel                       zoom in or out about the pointer
    Shift + wheel, or a sideways wheel  pan
    middle or right button drag, or Shift + left drag   pan
    double click                      show the whole recording again
    hover                             a hairline with its time; the tool tip names the fixation, saccade, blink or event under the pointer

The hand marks (`set_marks(store)`, see marks.py) have their own rows below the signal lanes, one row per lane, with the lane's name in the gutter:
    click a mark                      select it (the playhead stays); click on an empty place of a marks row: the playhead goes there and nothing is selected
    drag a mark, or an end of a stretch    move it, or change its start or end (one undo step, saved when the mouse is released); Escape while dragging cancels
    drag on an empty place of a marks row  make a stretch (a span) from the press to the release
    double click a mark               ask to edit it (`markEditRequested`); on an empty place: make a point there and ask to edit it
    hover                             the tool tip shows the label, the time and the note
They are drawn in the overlay (not in the cached picture), only what is in the visible window (a search in the sorted start times), and marks that fall into
the same pixel column of a row are drawn once, so 5,000 marks cost a few hundred shapes (`marks_drawn`, `last_marks_ms`).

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

from PySide6.QtCore import QLineF, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from . import theme
from .controller import INTERVAL_KEYS
from .marks import DEFAULT_LANE, MIN_SPAN_MS as MARK_MIN_SPAN_MS, NO_LABEL, is_generated
from .scale import MIN_SPAN_MS, break_runs, format_time, interval_range, nice_step, pan_view, split_runs, visible_points, zoom_about

__all__ = ["TimelineView", "draw_track", "GUTTER", "RULER_H", "LANE_H", "WIDE_FACTOR", "MARK_ROW_H", "MAX_MARK_ROWS"]

GUTTER, RIGHT_PAD, RULER_H, LANE_H, ROW_GAP, MIN_TRACK_H, MAX_TRACK_H, BOTTOM_PAD = 180, 14, 30, 22, 6, 50, 150, 8
LANE_LABELS = {"fixations": "Fixations", "saccades": "Saccades", "blinks": "Blinks"}
VALUE_MIN_ROW_H = 40                                  # a track needs this much height for the value under the playhead (a line below its name)
MARK_ROW_H = 24                                      # one row per lane of the hand marks, below the signal lanes
MAX_MARK_ROWS = 4                                     # more lanes than this share the last row ("Other lanes")
MIN_VIEW_H, MIN_VIEW_W = 150, 360                     # the least size of the timeline whatever it shows (its minimum size hint is never below this)
MIN_HINT_TRACKS = 6                                   # the window's minimum height makes room for this many shown tracks at most: ticking all 13 IMU columns must not make it taller than a screen
OTHER_LANES = "Other lanes"
MARK_COLOUR_SLOTS = (1, 5, 3, 4)                      # which of the theme's series colours the mark rows use, in order (purple, blue, amber, pink)
MARK_EDGE_PX = 6                                      # the width of the grip at each end of a stretch that resizes it
MARK_DENSE = 150                                      # a row with more marks than this in view draws the plain ones in batches
MARK_LABEL_CAP = 80                                   # at most this many text labels are drawn in one paint (a long recording can hold 5,000 marks)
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
    markEditRequested = Signal(str)                   # a double click on a mark (or on an empty place, which makes a point first): the id of the mark to edit

    def __init__(self, controller, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctl = controller
        self.marks = None                                 # the MarkStore whose marks are drawn and edited here (set_marks)
        self._mark_drag: dict | None = None
        self._rubber: tuple | None = None                 # (x_from, x_to, row y) of a stretch that is being made
        self.marks_drawn = 0                              # shapes drawn for marks in the last paint
        self.last_marks_ms = 0.0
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
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)            # a click gives the focus, so that Escape can give up a drag or clear the selection
        self._mark_rows_seen = 0                                  # how many mark rows the minimum size hint was last made for
        self._min_track_h = MIN_TRACK_H
        self.min_track_h = MIN_TRACK_H                            # the compact layout of a small screen lowers it (window._set_layout_mode) so that the lanes and the marks stay in view
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)       # (no setMinimumSize: minimumSizeHint is the minimum, and it follows the rows)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        controller.positionChanged.connect(self.on_position)
        controller.visibleChanged.connect(self._visible_changed)
        if hasattr(controller, "tracksChanged"):
            controller.tracksChanged.connect(self.update)              # a track came, was replaced or went (the phone speed): the cache keys hold the version of the tracks, so the pictures are drawn again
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

    @property
    def min_track_h(self) -> int:
        return self._min_track_h

    @min_track_h.setter
    def min_track_h(self, value: int) -> None:
        self._min_track_h = int(value)
        self.updateGeometry()                                     # the minimum size hint follows the height of the tracks

    def rows(self, height: float | None = None, max_tracks: int | None = None) -> list:
        """[(kind, key, y, height), ...] top to bottom below the ruler: tracks share the height that the lanes leave. `height`: lay the rows out for a widget of this height
        instead of the real one (0 gives every track its minimum height: `need_height` asks that); `max_tracks`: only the first so many shown tracks (the minimum size hint's cap)."""
        tracks, lanes, mark_rows = self.shown_tracks(), self.shown_lanes(), self.mark_lanes()
        if max_tracks is not None:
            tracks = tracks[:max_tracks]
        avail = (self.height() if height is None else height) - RULER_H - BOTTOM_PAD - len(lanes) * (LANE_H + ROW_GAP) - len(mark_rows) * (MARK_ROW_H + ROW_GAP)
        out, y = [], float(RULER_H)
        if tracks:
            th = max(self.min_track_h, min(MAX_TRACK_H, avail / len(tracks) - ROW_GAP))
            for td in tracks:
                out.append(("track", td.id, y, th))
                y += th + ROW_GAP
        for key in lanes:
            out.append(("lane", key, y, float(LANE_H)))
            y += LANE_H + ROW_GAP
        for name in mark_rows:
            out.append(("mark", name, y, float(MARK_ROW_H)))
            y += MARK_ROW_H + ROW_GAP
        return out

    # ---- the hand marks
    def set_marks(self, store) -> None:
        """Draw and edit the marks of `store` (a marks.MarkStore) in rows below the lanes; None takes them away."""
        if self.marks is not None:
            for sig, slot in ((self.marks.changed, self._marks_changed), (self.marks.selectionChanged, self.update)):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
        self.marks, self._mark_drag, self._rubber = store, None, None
        if store is not None:
            store.changed.connect(self._marks_changed)
            store.selectionChanged.connect(self.update)
        self._marks_changed()

    def _marks_changed(self) -> None:
        n = len(self.mark_lanes())
        if n != self._mark_rows_seen:                            # a lane came or went: the rows need another height
            self._mark_rows_seen = n
            self.updateGeometry()
        self.update()

    def _visible_changed(self) -> None:
        self.updateGeometry()                                    # a track or a lane was ticked or unticked: the rows need another height
        self.update()

    def mark_lanes(self) -> list:
        """The names of the rows of the marks: every lane that is in use (the default lane always, so that there is a place to drag), at most MAX_MARK_ROWS; the lanes
        after that share the last row, which is then called "Other lanes"."""
        if self.marks is None or not self.marks.enabled:
            return []
        lanes = self.marks.lanes()
        return lanes if len(lanes) <= MAX_MARK_ROWS else lanes[:MAX_MARK_ROWS - 1] + [OTHER_LANES]

    def mark_row_index(self, lane: str) -> int:
        rows = self.mark_lanes()
        if lane in rows and lane != OTHER_LANES:
            return rows.index(lane)
        return len(rows) - 1 if rows and OTHER_LANES in rows else 0

    def _mark_rows(self) -> list:
        return [r for r in self.rows() if r[0] == "mark"]

    @staticmethod
    def _mark_colour(t: theme.Tokens, row: int) -> QColor:
        return QColor(t.series[MARK_COLOUR_SLOTS[row % len(MARK_COLOUR_SLOTS)] % len(t.series)])

    def _mark_extent(self, it: dict) -> tuple:
        """(left, right) in widget pixels of a mark: a stretch from its start to its end, a point as its centre twice."""
        x0 = self.x_at(it["t0_ms"])
        return x0, (x0 if it["t1_ms"] is None else self.x_at(it["t1_ms"]))

    def mark_rect(self, ident: str) -> QRectF | None:
        """Where a mark is drawn now (its row, from its left to its right; a point is 12 px wide), None when it is not in the visible window."""
        it = self.marks.get(ident) if self.marks is not None else None
        if it is None:
            return None
        rows = self._mark_rows()
        if not rows:
            return None
        _kind, _name, y, h = rows[self.mark_row_index(it["lane"])]
        x0, x1 = self._mark_extent(it)
        if it["t1_ms"] is None:
            x0, x1 = x0 - 6.0, x0 + 6.0
        else:
            x1 = max(x1, x0 + 3.0)
        if x1 < self.plot_x0() or x0 > self.plot_x0() + self.plot_w():
            return None
        return QRectF(x0, y + 2, x1 - x0, h - 4)

    def mark_at(self, x: float, y: float) -> tuple | None:
        """(id, zone) of the mark under the pointer ("left" and "right" are the grips of a stretch, "body" the rest of it, "point" a point), None when there is none. A point
        wins over a stretch, a narrower stretch over a wider one (so a mark inside another can be reached)."""
        store = self.marks
        rows = self._mark_rows()
        if store is None or not rows or x < self.plot_x0() or x > self.plot_x0() + self.plot_w():
            return None
        row = next((i for i, (_k, _n, ry, rh) in enumerate(rows) if ry <= y <= ry + rh), None)
        if row is None:
            return None
        slack = 5.0 / self.plot_w() * (self.v1 - self.v0)              # a point is hit within 5 px
        ms = self.time_at(x)
        starts = store.starts()
        lo = bisect.bisect_left(starts, ms - store.longest_span_ms() - slack)
        hi = bisect.bisect_right(starts, ms + slack)
        best, best_rank = None, None
        for it in store.items()[lo:hi]:
            if self.mark_row_index(it["lane"]) != row:
                continue
            if it["t1_ms"] is None:
                if abs(it["t0_ms"] - ms) <= slack:
                    rank = (0, abs(it["t0_ms"] - ms))
                    if best_rank is None or rank < best_rank:
                        best, best_rank = (it["id"], "point"), rank
            elif it["t0_ms"] - slack <= ms <= it["t1_ms"] + slack:
                x0, x1 = self._mark_extent(it)
                zone = "left" if x - x0 <= MARK_EDGE_PX and x1 - x0 > 2 * MARK_EDGE_PX else "right" if x1 - x <= MARK_EDGE_PX and x1 - x0 > 2 * MARK_EDGE_PX else "body"
                rank = (1, x1 - x0)
                if best_rank is None or rank < best_rank:
                    best, best_rank = (it["id"], zone), rank
        return best

    def need_height(self) -> int:
        """The height that every row needs: the rows laid out for a widget of height 0 (every track at its minimum height, `min_track_h`; at most MIN_HINT_TRACKS tracks)
        end at the bottom of the last row, plus BOTTOM_PAD. It is made from `rows`, so a row that is added there is counted here without anyone remembering to."""
        rows = self.rows(0.0, MIN_HINT_TRACKS)
        bottom = max([y + h for _kind, _key, y, h in rows] or [float(RULER_H)])
        return int(-(-(bottom + BOTTOM_PAD) // 1))

    def minimumSizeHint(self):
        """The smallest size at which no row is cut: it grows with the rows (the tracks, lanes and mark rows that are shown), never below MIN_VIEW_W x MIN_VIEW_H."""
        return QSize(MIN_VIEW_W, max(MIN_VIEW_H, self.need_height()))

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
        return (self.width(), self.height(), round(self.devicePixelRatioF(), 3), theme.current().name, self._rows_key(), len(self.ctl.tracks), getattr(self.ctl, "tracks_version", 0))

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
            elif kind == "mark":                                          # a row of hand marks: the lane's name in the gutter, in the colour of its marks
                self._label(p, t, y, key, self._mark_colour(t, self.mark_row_index(key)), base, two_lines=False, h=h)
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
            elif kind == "lane":
                colour = QColor({"fixations": t.lane_fixation, "saccades": t.lane_saccade, "blinks": t.lane_blink}[key])
                bars += self._paint_lane(p, key, y, h, colour, t0, t1, ppm)                # (a marks row has only its grid here: the marks are drawn in the overlay)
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
        key = (self.width(), self.height(), round(self.devicePixelRatioF(), 3), theme.current().name, self._rows_key(), len(self.ctl.tracks), getattr(self.ctl, "tracks_version", 0))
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
            if kind != "track" or h < VALUE_MIN_ROW_H:                 # (a thin track of the compact layout has no room for a second line: it would be drawn over the next row)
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
        self._paint_marks(p, t, rows)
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

    def _paint_marks(self, p: QPainter, t: theme.Tokens, rows: list) -> None:
        """The hand marks in their rows: stretches as boxes, points as a stem with a round head, the selected one highlighted on top. Only the visible window is looked at (a
        search in the sorted start times, widened by the longest stretch) and marks in one 2-pixel column of a row are drawn once, so the work is bounded by the width of the
        window, not by the number of marks."""
        self.marks_drawn = 0
        store = self.marks
        mark_rows = [r for r in rows if r[0] == "mark"]
        if store is None or not mark_rows:
            return
        started = time.perf_counter()
        x_lo, pw = self.plot_x0(), self.plot_w()
        x_hi = x_lo + pw
        per_ms = (self.v1 - self.v0) / pw
        starts, items, selected = store.starts(), store.items(), store.selected
        lo = bisect.bisect_left(starts, self.v0 - store.longest_span_ms() - 8 * per_ms)
        hi = bisect.bisect_right(starts, self.v1 + 8 * per_ms)
        per_row: list = [[] for _ in mark_rows]
        last_col: list = [None] * len(mark_rows)
        on_top = None
        for it in items[lo:hi]:
            x0, x1 = self._mark_extent(it)
            point = it["t1_ms"] is None
            if (x1 if not point else x0 + 6) < x_lo or (x0 if not point else x0 - 6) > x_hi:
                continue
            r = min(self.mark_row_index(it["lane"]), len(mark_rows) - 1)
            if it["id"] == selected:
                on_top = (r, it, x0, x1)
                continue
            if x1 - x0 < 2.0:                                              # a point or a very short stretch: one per 2-pixel column and row
                col = int(x0 // 2)
                if last_col[r] == col:
                    continue
                last_col[r] = col
            per_row[r].append((it, x0, x1))
        if on_top is not None:
            per_row[on_top[0]].append(on_top[1:])
        p.save()
        first_y, last = mark_rows[0][2], mark_rows[-1]
        p.setClipRect(QRectF(x_lo, first_y - 1, pw, last[2] + last[3] - first_y + 2))
        small = _font(self.font(), theme.FONT_PX["caption"])
        fm = QFontMetrics(small)
        p.setFont(small)
        labels = drawn = 0
        for r, (_kind, _name, y, h) in enumerate(mark_rows):
            colour, entries = self._mark_colour(t, r), per_row[r]
            top, bottom = y + 3.0, y + h - 3.0
            if len(entries) > MARK_DENSE:                                  # a crowded row: the plain marks in two batched calls (no heads, no labels), the rest one by one
                plain = [e for e in entries if e[0]["id"] != selected and not is_generated(e[0])]
                entries = [e for e in entries if e[0]["id"] == selected or is_generated(e[0])]
                boxes, stems = [], []
                for it, x0, x1 in plain:
                    if it["t1_ms"] is None:
                        stems.append(QLineF(x0, top, x0, bottom))
                    else:
                        a = max(x0, x_lo - 2.0)
                        boxes.append(QRectF(a, top, min(max(x1, x0 + 3.0), x_hi + 2.0) - a, bottom - top))
                body = QColor(colour)
                body.setAlphaF(0.40)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                p.setPen(QPen(colour, 1.0))
                p.setBrush(body)
                p.drawRects(boxes)
                p.setPen(QPen(colour, 2.0))
                p.drawLines(stems)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                drawn += len(plain)
            for k, (it, x0, x1) in enumerate(entries):
                point, made, chosen = it["t1_ms"] is None, is_generated(it), it["id"] == selected
                line = QColor(t.accent_text if chosen else (t.text_faint if made else colour))
                fill = QColor(t.accent if chosen else (t.text_faint if made else colour))
                fill.setAlphaF(0.62 if chosen else (0.16 if made else 0.40))
                if point:
                    p.setPen(QPen(line, 2.0))
                    p.drawLine(QPointF(x0, top), QPointF(x0, bottom))
                    p.setPen(QPen(line, 1.5))
                    p.setBrush(QColor(t.accent if chosen else (t.panel if made else colour)))
                    head = 4.5 if chosen else 3.5
                    p.drawEllipse(QPointF(x0, top + 4.5), head, head)
                    text_x, limit = x0 + 9.0, (min(entries[k + 1][1] - 6.0, x0 + 180.0) if k + 1 < len(entries) and entries[k + 1][1] > x0 else x0 + 180.0)
                else:
                    a, b = max(x0, x_lo - 2.0), min(max(x1, x0 + 3.0), x_hi + 2.0)
                    p.setPen(QPen(line, 2.0 if chosen else 1.0, Qt.PenStyle.DashLine if made else Qt.PenStyle.SolidLine))
                    p.setBrush(fill)
                    p.drawRoundedRect(QRectF(a, top, b - a, bottom - top), 3.0, 3.0)
                    if chosen and not made and x1 - x0 > 2 * MARK_EDGE_PX:                 # the grips: where a drag resizes
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(QColor(t.accent_text))
                        p.drawRoundedRect(QRectF(x0 + 1.5, top + 4, 3.0, bottom - top - 8), 1.5, 1.5)
                        p.drawRoundedRect(QRectF(x1 - 4.5, top + 4, 3.0, bottom - top - 8), 1.5, 1.5)
                    text_x, limit = max(a, x_lo) + 7.0, min(b, x_hi) - 6.0
                drawn += 1
                if it["label"] and labels < MARK_LABEL_CAP and limit - text_x >= 26.0:
                    p.setPen(QColor(t.text))
                    p.drawText(QPointF(text_x, (top + bottom) / 2.0 + fm.ascent() / 2.0 - 1.0), fm.elidedText(it["label"], Qt.TextElideMode.ElideRight, int(limit - text_x)))
                    labels += 1
        if self._rubber is not None:
            xa, xb, ry = self._rubber
            band = QColor(t.accent)
            band.setAlphaF(0.30)
            p.setPen(QPen(QColor(t.accent_text), 1.0, Qt.PenStyle.DashLine))
            p.setBrush(band)
            p.drawRect(QRectF(min(xa, xb), ry + 3, abs(xb - xa), MARK_ROW_H - 6))
        p.restore()
        self.marks_drawn = drawn
        self.last_marks_ms = (time.perf_counter() - started) * 1000.0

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
            if self._marks_press(ev):
                return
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
        elif self.drag in ("mark", "mark_new"):
            self._marks_move(x)
        else:
            self._tooltip(ev)
            self._marks_cursor(ev.position().x(), ev.position().y())
        self.update()

    def mouseReleaseEvent(self, ev) -> None:
        if self.drag == "pan":
            self.unsetCursor()
        drag, md = self.drag, self._mark_drag
        self.drag, self._mark_drag, self._rubber = None, None, None
        if md is not None and self.marks is not None:
            if drag == "mark":
                if md["moved"]:
                    self.marks.end_live()                                   # one undo step, one save, however long the drag was
            elif drag == "mark_new":
                if md["moved"]:
                    t1 = min(max(self.time_at(ev.position().x()), 0.0), self.marks.duration_ms)
                    self.marks.add_span(min(md["t0"], t1), max(md["t0"], t1), lane=md["lane"])
                else:                                                       # a click on an empty place: the playhead goes there, nothing is selected
                    self.ctl.seek_time(min(max(md["t0"], 0.0), self.hi))
                    self.marks.select(None)
        self.update()

    def mouseDoubleClickEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton:
            if self._marks_double_click(ev):
                return
            self.reset_view()

    def keyPressEvent(self, ev) -> None:
        if ev.key() == Qt.Key.Key_Escape and self.marks is not None:
            if self.drag in ("mark", "mark_new"):                           # a drag that is under way is given up
                self.marks.cancel_live()
                self.drag, self._mark_drag, self._rubber = None, None, None
            else:
                self.marks.select(None)
            self.update()
            ev.accept()
            return
        super().keyPressEvent(ev)

    # ---- the marks and the mouse
    def _mark_row_at(self, y: float):
        rows = self._mark_rows()
        for i, (_kind, name, ry, rh) in enumerate(rows):
            if ry <= y <= ry + rh:
                return i, name, ry
        return None

    def _marks_press(self, ev) -> bool:
        """A press in a row of marks: on a mark it selects it and may start moving or resizing it; on an empty place it may start a new stretch. True when the press was theirs."""
        store = self.marks
        x, y = ev.position().x(), ev.position().y()
        if store is None or not store.enabled or x < self.plot_x0() - 4:
            return False
        row = self._mark_row_at(y)
        if row is None:
            return False
        hit = self.mark_at(x, y)
        if hit is not None:
            ident, zone = hit
            store.select(ident)
            it = store.get(ident)
            if it is not None and not is_generated(it):                      # a mark of the stimulus part is only selected: it is never moved or stretched here
                self.drag = "mark"
                self._mark_drag = {"id": ident, "zone": "move" if zone in ("body", "point") else zone, "x0": x, "t0": it["t0_ms"], "t1": it["t1_ms"], "moved": False}
            return True
        _i, name, ry = row
        self.drag = "mark_new"
        self._mark_drag = {"lane": DEFAULT_LANE if name == OTHER_LANES else name, "x0": x, "t0": self.time_at(x), "row_y": ry, "moved": False}
        return True

    def _marks_move(self, x: float) -> None:
        d, store = self._mark_drag, self.marks
        if d is None or store is None:
            return
        dx = x - d["x0"]
        if self.drag == "mark_new":
            if not d["moved"] and abs(dx) < 4:
                return
            d["moved"] = True
            lo, hi = self.plot_x0(), self.plot_x0() + self.plot_w()
            self._rubber = (min(max(d["x0"], lo), hi), min(max(x, lo), hi), d["row_y"])
            return
        if not d["moved"]:
            if abs(dx) < 3:
                return
            d["moved"] = True
            store.begin_live()
        span, w, dur = self.v1 - self.v0, self.plot_w(), store.duration_ms
        dt = dx / max(1.0, w) * span
        min_len = max(MARK_MIN_SPAN_MS, 2.0 * span / max(1.0, w))
        t0, t1 = d["t0"], d["t1"]
        if d["zone"] == "move":
            length = 0.0 if t1 is None else t1 - t0
            t0 = min(max(d["t0"] + dt, 0.0), max(0.0, dur - length))
            t1 = None if t1 is None else t0 + length
        elif d["zone"] == "left":
            t0 = min(max(d["t0"] + dt, 0.0), max(0.0, t1 - min_len))
        else:
            t1 = min(max(d["t1"] + dt, t0 + min_len), dur)
        store.patch_live(d["id"], t0, t1)

    def _marks_double_click(self, ev) -> bool:
        store = self.marks
        x, y = ev.position().x(), ev.position().y()
        if store is None or not store.enabled or x < self.plot_x0() - 4:
            return False
        row = self._mark_row_at(y)
        if row is None:
            return False
        hit = self.mark_at(x, y)
        if hit is not None:
            store.select(hit[0])
            self.markEditRequested.emit(hit[0])
            return True
        _i, name, _ry = row
        it = store.add_point(min(max(self.time_at(x), 0.0), store.duration_ms), lane=DEFAULT_LANE if name == OTHER_LANES else name)
        if it is not None:
            self.markEditRequested.emit(it["id"])
        return True

    def _marks_cursor(self, x: float, y: float) -> None:
        """Over the end of a stretch the pointer says that a drag resizes it, over a mark that it moves it."""
        if self.marks is None:
            return
        hit = self.mark_at(x, y)
        it = self.marks.get(hit[0]) if hit is not None else None
        if it is None or is_generated(it):
            if self.cursor().shape() != Qt.CursorShape.ArrowCursor:
                self.unsetCursor()
        else:
            self.setCursor(Qt.CursorShape.SizeHorCursor if hit[1] in ("left", "right") else Qt.CursorShape.SizeAllCursor)

    def mark_tip(self, it: dict) -> str:
        """The label, the time and the note of a mark, for its tool tip."""
        when = format_time(it["t0_ms"]) if it["t1_ms"] is None else f"{format_time(it['t0_ms'])} - {format_time(it['t1_ms'])} ({(it['t1_ms'] - it['t0_ms']) / 1000.0:.1f} s)"
        lines = [it["label"] or NO_LABEL, when]
        if it["lane"] != DEFAULT_LANE:
            lines.append(f"Lane: {it['lane']}")
        if it["note"]:
            lines.append(it["note"][:160] + ("..." if len(it["note"]) > 160 else ""))
        if is_generated(it):
            lines.append("Made by the stimulus part of the browser viewer: shown here, not changed here.")
        return "\n".join(lines)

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
            hit = self.mark_at(x, y)
            if hit is not None:
                text = self.mark_tip(self.marks.get(hit[0]))
            for kind, key, ry, rh in self.rows():
                if not text and kind == "lane" and ry <= y <= ry + rh:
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
