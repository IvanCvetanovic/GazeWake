"""The data-check timeline of one participant of a study: one lane per data source (study_model.SOURCES, in that order) with the stretches the source has data for, on an
axis of LOCAL clock times (the study's `local_tz`), the walk shaded across all lanes.

    timeline = StudyTimeline(thememgr)
    timeline.set_participant(participant, info.settings)      # a study_model.ParticipantInfo and StudySettings; the view starts at the walk
    timeline.show_whole_day(); timeline.show_walk()

The view starts at the walk plus `pad_min` minutes on both sides (without a walk: the eye recording, then all data, then the whole day). The wheel zooms around the
pointer, a drag with the left button pans, the keys are Left / Right (pan; with Shift further), + and - (zoom), Home (whole day) and W (the walk). A finding with a
suggested shift is drawn as a striped "ghost" of the shifted stretches with the words "if shifted by +2 h": a picture only. Nothing here ever changes the data.

All times are whole seconds since 1970-01-01 UTC, as in study_model. The numbers (ticks, clock times, which window to show) are plain functions and methods that can be
asked without painting: x_of, time_at, span_rects, ghost_rects, ticks, lane_notes, hover_text. All colours come from theme.current() while painting.
"""
from __future__ import annotations

import datetime as dt
import html
import math

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from gazewake import timeutil

from . import theme
from .scale import pan_view, zoom_about
from .study_model import SOURCE_NAMES, SOURCES, Span, StudySettings

__all__ = ["StudyTimeline", "LocalClock", "tick_step", "tick_times", "day_range", "default_view", "shift_text", "ghost_spans", "day_text", "duration_text",
           "source_colour", "MIN_VIEW_S", "MONTHS"]

MIN_VIEW_S = 60.0                                      # the timeline cannot be zoomed in further than one minute (the data are looked at by the minute)
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_EPOCH = dt.datetime(1970, 1, 1)
_DAY = 86400
_STEPS_S = (60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, _DAY, 2 * _DAY, 7 * _DAY, 30 * _DAY, 91 * _DAY, 365 * _DAY, 3650 * _DAY)
_MAX_TICKS = 500                                       # a guard: never more ticks than this, whatever the window
RULER_H = 36
BOTTOM_PAD = 6
RIGHT_PAD = 12
MIN_LANE_H, WANTED_LANE_H, MAX_LANE_H = 24, 36, 46
TICK_SPACING = 64                                      # the least number of pixels between two tick labels
SOURCE_SERIES = {"eye": 0, "gps": 5, "wrist": 1, "air": 2, "weather": 3}       # which of the theme's data colours a source has


def source_colour(tokens: theme.Tokens, source: str) -> str:
    return tokens.series[SOURCE_SERIES.get(source, 0)]


class LocalClock:
    """Clock times of one time zone. The zone's offset is asked once per quarter of an hour (zone rules change on quarter hours only) and kept. A zone that this PC
    cannot use gives UTC instead: `zone` then says "UTC" and `fallback` is True (the screen says so)."""

    def __init__(self, tz: str):
        self.requested = tz
        try:
            timeutil.validate_tz(tz)
            timeutil.utc_offset_s(0, tz)
            self.zone, self.fallback = tz, False
        except Exception:                                       # noqa: BLE001 - an unknown name, or a PC without time zone rules
            self.zone, self.fallback = "UTC", True
        self._offsets: dict = {}

    def offset(self, t: float) -> int:
        """Seconds to add to UTC to get the clock time at the instant `t`."""
        k = int(t // 900)
        found = self._offsets.get(k)
        if found is None:
            try:
                found = timeutil.utc_offset_s(k * 900 * 1_000_000_000, self.zone)
            except Exception:                                   # noqa: BLE001 - an instant the zone service cannot answer for
                found = 0
            self._offsets[k] = found
        return found

    def local(self, t: float) -> dt.datetime:
        """The wall clock at `t` as a naive datetime; an instant outside the calendar is held at its first or last day."""
        try:
            return _EPOCH + dt.timedelta(seconds=math.floor(t) + self.offset(t))
        except (OverflowError, ValueError):
            return dt.datetime.max if t > 0 else dt.datetime.min

    def utc_of(self, wall_s: int) -> int:
        """The instant of a wall-clock time given as seconds since 1970 read as if it were UTC. The repeated hour gives the first of the two; a time that the clocks
        jumped over gives the instant that many seconds after the jump."""
        candidates = {self.offset(wall_s - _DAY), self.offset(wall_s + _DAY)}
        valid = [o for o in candidates if self.offset(wall_s - o) == o]
        return wall_s - (max(valid) if valid else min(candidates))

    def hhmm(self, t: float) -> str:
        d = self.local(t)
        return f"{d.hour:02d}:{d.minute:02d}"

    def day(self, t: float) -> str:
        d = self.local(t)
        return f"{d.day} {MONTHS[d.month - 1]}"

    def full_day(self, t: float) -> str:
        d = self.local(t)
        return f"{d.day} {MONTHS[d.month - 1]} {d.year}"

    def month(self, t: float) -> str:
        d = self.local(t)
        return f"{MONTHS[d.month - 1]} {d.year}"

    def range_text(self, start: float, end: float) -> str:
        """'09:45 to 09:59'; with the dates when the two lie on different days, and with the years when they lie in different years."""
        first, last = self.local(start).date(), self.local(end).date()
        if first == last:
            return f"{self.hhmm(start)} to {self.hhmm(end)}"
        day = self.day if first.year == last.year else self.full_day
        return f"{day(start)} {self.hhmm(start)} to {day(end)} {self.hhmm(end)}"


def day_text(day: str) -> str:
    """'2031-06-03' -> '3 Jun 2031' (the text as it is when it is not such a date)."""
    try:
        d = dt.date.fromisoformat(day)
    except (TypeError, ValueError):
        return str(day)
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def duration_text(seconds: float) -> str:
    s = int(round(seconds))
    if s < 60:
        return f"{s} s"
    minutes = int(s / 60.0 + 0.5)
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def shift_text(seconds: int) -> str:
    """The size and direction of a shift: '+2 h', '-1 h', '+1 h 30 min', '-45 s' (+ = later)."""
    sign = "-" if seconds < 0 else "+"
    hours, rest = divmod(abs(int(seconds)), 3600)
    minutes, secs = divmod(rest, 60)
    parts = ([f"{hours} h"] if hours else []) + ([f"{minutes} min"] if minutes else []) + ([f"{secs} s"] if secs else [])
    return sign + (" ".join(parts) or "0 s")


def day_range(clock: LocalClock, day: str):
    """(start, end) of the local day 'YYYY-MM-DD': 23, 24 or 25 hours; None when `day` is not a date."""
    try:
        d = dt.date.fromisoformat(day)
    except (TypeError, ValueError):
        return None
    wall = (d.toordinal() - _EPOCH.toordinal()) * _DAY
    return clock.utc_of(wall), clock.utc_of(wall + _DAY)


def _extent(spans):
    spans = list(spans)
    return (min(s.start_s for s in spans), max(s.end_s for s in spans)) if spans else None


def default_view(participant, pad_s: float, day=None):
    """(start, end) of the view a participant opens with: the walk plus `pad_s` on both sides; without a walk the eye recording, else all data, else the day (`day` as
    from `day_range`), else None. Never shorter than MIN_VIEW_S."""
    found = None
    if participant is not None:
        if participant.walk is not None:
            found = (participant.walk.start_s, participant.walk.end_s)
        else:
            eye = participant.sources.get("eye")
            found = _extent(eye.spans) if eye is not None else None
            if found is None:
                found = _extent(s for src in participant.sources.values() for s in src.spans)
    if found is not None:
        a, b = found[0] - pad_s, found[1] + pad_s
    elif day is not None:
        a, b = day
    else:
        return None
    if b - a < MIN_VIEW_S:
        middle = (a + b) / 2.0
        a, b = middle - MIN_VIEW_S / 2.0, middle + MIN_VIEW_S / 2.0
    return float(a), float(b)


def ghost_spans(participant) -> list:
    """[(source, shift in seconds, [shifted Span, ...]), ...]: for every suggestion of a finding the source's stretches moved by it, each pair once. A picture only:
    the participant's own spans are never touched."""
    out, seen = [], set()
    if participant is None:
        return out
    for finding in participant.findings:
        shift, source = finding.suggestion_s, finding.source
        if not shift or source not in SOURCES or (source, shift) in seen:
            continue
        seen.add((source, shift))
        info = participant.sources.get(source)
        if info is not None and info.spans:
            out.append((source, shift, [Span(s.start_s + shift, s.end_s + shift, s.kind) for s in info.spans]))
    return out


def tick_step(span_s: float, max_ticks: int) -> int:
    """The smallest round step (1 minute ... days) with at most `max_ticks` ticks in a window of `span_s` seconds."""
    max_ticks = max(1, int(max_ticks))
    for step in _STEPS_S:
        if span_s / step <= max_ticks:
            return step
    return _STEPS_S[-1]


def tick_times(clock: LocalClock, v0: float, v1: float, step: int) -> list:
    """The instants in [v0, v1] at which the wall clock shows a whole multiple of `step`, in order. Across a change of the clocks the new offset is used, so the
    repeated hour is labelled both times and the missing hour not at all."""
    out: list = []
    u = float(v0)
    for _ in range(_MAX_TICKS):
        off = clock.offset(u)
        c = math.ceil((u + off) / step) * step - off
        after = clock.offset(c)
        if after != off:                                        # the clocks changed on the way: the next round time of the NEW clock
            other = math.ceil((u + after) / step) * step - after
            if other >= u and clock.offset(other) == after:
                c = other
        if c > v1:
            break
        if (c + clock.offset(c)) % step == 0 and (not out or c > out[-1]):
            out.append(c)
        u = max(c, u) + 1
    return out


def _font(base: QFont, px: int, bold: bool = False) -> QFont:
    f = QFont(base)
    f.setPixelSize(px)
    f.setBold(bold)
    return f


def _tip(text: str) -> str:
    """A tool tip that is shown as the plain text it is (file names and other words can hold '<')."""
    return "<qt>" + "<br>".join(html.escape(line) for line in text.split("\n")) + "</qt>"


class StudyTimeline(QWidget):
    """See the module's own text. `viewChanged(start, end)` after the shown window changed. `viewChosen(whole day)` when the person chose with a key which of
    the two views to see: the whole day (True) or the walk (False)."""

    viewChanged = Signal(float, float)
    viewChosen = Signal(bool)

    def __init__(self, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.participant = None
        self.settings = StudySettings()
        self.clock = LocalClock("UTC")
        self.v0, self.v1 = 0.0, 3600.0
        self.lo, self.hi = 0.0, 3600.0                          # how far the view can be panned and zoomed out
        self.day = None                                         # (start, end) of the participant's local day
        self.ghosts: list = []                                  # see ghost_spans
        self._drag = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMaximumHeight(RULER_H + MAX_LANE_H * len(SOURCES) + BOTTOM_PAD)      # the lanes grow no higher: no empty strip under them
        self.setAccessibleName("Data timeline")
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        if thememgr is not None:
            thememgr.changed.connect(self._theme_changed)

    def _theme_changed(self, _name: str) -> None:
        self.update()

    # ------------------------------------------------------------------------------------------------------------------------------ what is shown
    def set_participant(self, participant, settings: StudySettings | None = None) -> None:
        """Show this participant (None: nothing) with the study's settings (time zone, padding). The view starts at the walk (see default_view)."""
        self.settings = settings if settings is not None else StudySettings()
        if self.clock.requested != self.settings.local_tz:
            self.clock = LocalClock(self.settings.local_tz)
        self.participant = participant
        self._drag = None
        self.ghosts = ghost_spans(participant)
        self.day = day_range(self.clock, participant.day) if participant is not None else None
        pad = self._pad_s()
        ends: list = list(self.day) if self.day is not None else []
        if participant is not None:
            for info in participant.sources.values():
                ends += [t for s in info.spans for t in (s.start_s, s.end_s)]
            if participant.walk is not None:
                ends += [participant.walk.start_s, participant.walk.end_s]
        ends += [t for _source, _shift, spans in self.ghosts for s in spans for t in (s.start_s, s.end_s)]
        start = default_view(participant, pad, self.day)
        if start is not None:
            ends += list(start)
        self.lo, self.hi = (min(ends) - pad, max(ends) + pad) if ends else (0.0, 3600.0)
        if self.hi - self.lo < MIN_VIEW_S:
            self.hi = self.lo + MIN_VIEW_S
        self.setAccessibleDescription(self.summary())
        self.set_view(*(start if start is not None else (self.lo, self.hi)))
        self.update()

    def _pad_s(self) -> float:
        return max(0, self.settings.pad_min) * 60.0

    def summary(self) -> str:
        """What the picture says, in words (for a screen reader)."""
        p = self.participant
        if p is None:
            return "No participant is selected."
        lines = []
        if p.walk is not None:
            lines.append(f"Walk: {self.clock.range_text(p.walk.start_s, p.walk.end_s)}.")
        for source in SOURCES:
            info = p.sources.get(source)
            found = _extent(info.spans) if info is not None else None
            lines.append(f"{SOURCE_NAMES[source]}: {self.clock.range_text(*found) if found else 'nothing to show'}.")
        lines += [f"{SOURCE_NAMES[source]} if shifted by {shift_text(shift)}: suggestion only." for source, shift, _spans in self.ghosts]
        return " ".join(lines)

    # ------------------------------------------------------------------------------------------------------------------------------ the view
    def view(self) -> tuple:
        return self.v0, self.v1

    def set_view(self, v0: float, v1: float) -> None:
        full = self.hi - self.lo
        span = max(min(MIN_VIEW_S, full), min(full, v1 - v0))
        new = pan_view(v0, v0 + span, 0.0, self.lo, self.hi)
        if new != (self.v0, self.v1):
            self.v0, self.v1 = new
            self.viewChanged.emit(*new)
            self.update()

    def has_walk(self) -> bool:
        return self.participant is not None and self.participant.walk is not None

    def show_walk(self) -> None:
        """The walk with its padding (without a walk: what the participant opens with)."""
        found = default_view(self.participant, self._pad_s(), self.day)
        if found is not None:
            self.set_view(*found)

    def show_whole_day(self) -> None:
        """The participant's local day, from midnight to midnight."""
        self.set_view(*(self.day if self.day is not None else (self.lo, self.hi)))

    def zoom(self, factor: float, anchor: float | None = None) -> None:
        """`factor` < 1 zooms in; the instant `anchor` (default: the middle) stays where it is."""
        if anchor is None:
            anchor = (self.v0 + self.v1) / 2.0
        self.set_view(*zoom_about(self.v0, self.v1, anchor, factor, self.lo, self.hi, min_span=MIN_VIEW_S))

    def pan(self, seconds: float) -> None:
        self.set_view(*pan_view(self.v0, self.v1, seconds, self.lo, self.hi))

    # ------------------------------------------------------------------------------------------------------------------------------ geometry
    def label_w(self) -> int:
        fm = QFontMetrics(_font(self.font(), theme.FONT_PX["small"], True))
        return max(fm.horizontalAdvance(name) for name in SOURCE_NAMES.values()) + 24

    def lane_h(self) -> float:
        return max(float(MIN_LANE_H), min(float(MAX_LANE_H), (self.height() - RULER_H - BOTTOM_PAD) / len(SOURCES)))

    def plot_rect(self) -> QRectF:
        """The area of the lanes right of their names and under the ruler."""
        x0 = float(self.label_w())
        return QRectF(x0, float(RULER_H), max(1.0, self.width() - x0 - RIGHT_PAD), self.lane_h() * len(SOURCES))

    def x_of(self, t: float) -> float:
        r = self.plot_rect()
        return r.x() + (t - self.v0) / (self.v1 - self.v0) * r.width()

    def time_at(self, x: float) -> float:
        r = self.plot_rect()
        return self.v0 + (x - r.x()) / r.width() * (self.v1 - self.v0)

    def lane_rect(self, source: str) -> QRectF:
        r, h = self.plot_rect(), self.lane_h()
        return QRectF(r.x(), r.y() + SOURCES.index(source) * h, r.width(), h)

    def lane_at(self, y: float):
        for source in SOURCES:
            r = self.lane_rect(source)
            if r.top() <= y < r.bottom():
                return source
        return None

    def _bar(self, source: str, kind: str) -> tuple:
        """(top, height) of a stretch's bar in its lane. The wristband has two: the heart-rate bar and, under it, the thin line "on the wrist"."""
        lane = self.lane_rect(source)
        if source == "wrist":
            if kind == "worn":
                return lane.bottom() - 9.0, 4.0
            return lane.top() + 5.0, lane.height() - 17.0
        return lane.top() + 6.0, lane.height() - 12.0

    def _rect_of(self, source: str, span: Span):
        """The visible part of a stretch as a rectangle (at least 2 pixels wide), None when it is outside the view."""
        if span.end_s <= self.v0 or span.start_s >= self.v1:
            return None
        r = self.plot_rect()
        a, b = max(self.x_of(span.start_s), r.left()), min(self.x_of(span.end_s), r.right())
        if b - a < 2.0:
            a = max(r.left(), min(a, r.right() - 2.0))
            b = a + 2.0
        top, height = self._bar(source, span.kind)
        return QRectF(a, top, b - a, height)

    def span_rects(self, source: str) -> list:
        """[(Span, QRectF), ...] of the stretches of a source that are in the view."""
        info = self.participant.sources.get(source) if self.participant is not None else None
        if info is None:
            return []
        return [(s, r) for s in info.spans for r in (self._rect_of(source, s),) if r is not None]

    def ghost_rects(self, source: str) -> list:
        """[(shift, shifted Span, QRectF), ...] of the suggestions of a source that are in the view."""
        return [(shift, s, r) for src, shift, spans in self.ghosts if src == source for s in spans for r in (self._rect_of(source, s),) if r is not None]

    def walk_rect(self):
        """The shaded area of the walk (all lanes), None without a walk or when it is outside the view."""
        if not self.has_walk():
            return None
        walk, r = self.participant.walk, self.plot_rect()
        if walk.end_s <= self.v0 or walk.start_s >= self.v1:
            return None
        a, b = max(self.x_of(walk.start_s), r.left()), min(self.x_of(walk.end_s), r.right())
        return QRectF(a, r.top(), max(2.0, b - a), r.height())

    def ghost_labels(self) -> list:
        """[(source, shift, text, QRectF), ...]: where the words "if shifted by ..." go: right of the striped stretches, else left of them, else on them. When none of
        the source's own stretches is in the view, the words also say when it was recorded. When the source's own stretches are in the view and the striped ones are
        not (a track moved to the time of the eye recording), the words stand at the edge beyond which they lie, with an arrow and, if there is room, their times."""
        out: list = []
        fm = QFontMetrics(_font(self.font(), theme.FONT_PX["caption"], True))
        for source, shift, spans in self.ghosts:
            found = [(span, r) for s, span, r in self.ghost_rects(source) if s == shift]
            rects = [r for span, r in found if span.kind != "worn"] or [r for _span, r in found]      # beside the bars, not beside the wristband's thin line
            lane = self.lane_rect(source)
            h = min(18.0, lane.height() - 4.0)
            y = lane.center().y() - h / 2.0
            if not rects:
                label = self._edge_label(source, shift, spans, fm, y, h)
                if label is not None and not any(src == source and label[1].intersects(o) for src, _sh, _t, o in out):
                    out.append((source, shift) + label)
                continue
            texts = [f"if shifted by {shift_text(shift)}"]
            if not self.span_rects(source):
                longer = f"{texts[0]} (recorded {self.clock.range_text(*_extent(self.participant.sources[source].spans))})"
                if fm.horizontalAdvance(longer) + 14.0 <= lane.width():
                    texts.insert(0, longer)
            taken = [r for _s, r in self.span_rects(source)] + [r for src, _sh, _t, r in out if src == source]
            left_of, right_of = min(r.left() for r in rects), max(r.right() for r in rects)
            chosen = None
            for text in texts:                                   # beside the stripes when there is room (the longer words first) ...
                w = fm.horizontalAdvance(text) + 10.0
                for box in (QRectF(right_of + 5.0, y, w, h), QRectF(left_of - 5.0 - w, y, w, h)):
                    if chosen is None and box.left() >= lane.left() and box.right() <= lane.right() and not any(box.intersects(o) for o in taken):
                        chosen = (text, box)
            if chosen is None:                                   # ... else on them
                w = fm.horizontalAdvance(texts[0]) + 10.0
                chosen = (texts[0], QRectF(max(lane.left() + 2.0, min(left_of + 4.0, lane.right() - w - 2.0)), y, w, h))
            out.append((source, shift) + chosen)
        return out

    def _edge_label(self, source: str, shift: int, spans: list, fm: QFontMetrics, y: float, h: float):
        """(text, QRectF) for a suggestion whose stretches lie wholly before or after the view while the source's own data are in it; else None (without data in
        view the lane's note says where to look). The shorter words are taken when the longer ones would cover the data."""
        own = [r for _span, r in self.span_rects(source)]
        first, last = _extent([s for s in spans if s.kind != "worn"] or spans)
        if not own or (first < self.v1 and last > self.v0):
            return None
        later, lane = first >= self.v1, self.lane_rect(source)
        words = f"if shifted by {shift_text(shift)}"
        for text in (f"{words}: {self.clock.range_text(first, last)}", words):
            text = f"{text} >" if later else f"< {text}"
            w = fm.horizontalAdvance(text) + 10.0
            box = QRectF(lane.right() - w - 2.0 if later else lane.left() + 2.0, y, w, h)
            if not any(box.intersects(o) for o in own):
                break
        return text, box

    def lane_notes(self) -> list:
        """[(source, text, QRectF), ...]: the words in a lane that shows no stretch in the view: why it is empty, and where its data are."""
        p, out = self.participant, []
        if p is None:
            return out
        fm = QFontMetrics(_font(self.font(), theme.FONT_PX["small"]))
        labels = self.ghost_labels()
        for source in SOURCES:
            if self.span_rects(source) or any(src == source and "(recorded" in words for src, _sh, words, _r in labels):
                continue                                         # something is in view, or the words of a suggestion say where the data are
            info = p.sources.get(source)
            found = _extent(info.spans) if info is not None else None
            right = False
            if found is None:
                status = info.status if info is not None else "missing"
                texts = {"missing": ("not found",), "problem": ("cannot be shown (see the list below)", "cannot be shown")}.get(status, ("no data",))
            elif found[1] <= self.v0:
                when = self.clock.range_text(*found)
                texts = (f"< recorded {when}", f"< {when}", "< earlier")
            elif found[0] >= self.v1:
                when = self.clock.range_text(*found)
                texts, right = (f"recorded {when} >", f"{when} >", "later >"), True
            else:
                texts = ("no data in this view",)
            lane = self.lane_rect(source)
            top, height = self._bar(source, "data")             # the words stand where the bar would be (the wristband's thin line under it stays free)
            taken = [r for _s, _sp, r in self.ghost_rects(source)] + [r for src, _sh, _t, r in labels if src == source]
            for text in texts:
                w = fm.horizontalAdvance(text) + 6.0
                box = QRectF(lane.right() - w - 4.0 if right else lane.left() + 4.0, top - 2.0, w, height + 4.0)
                if w + 8.0 <= lane.width() and not any(box.intersects(o) for o in taken):
                    out.append((source, text, box))
                    break
        return out

    def _step(self) -> int:
        return tick_step(self.v1 - self.v0, int(self.plot_rect().width() // TICK_SPACING))

    def ticks(self) -> list:
        """[(instant, label), ...] of the ruler: clock times 'HH:MM', dates when the window is days long, months with their year when it is months long."""
        step = self._step()
        label = self.clock.month if step >= 30 * _DAY else self.clock.day if step >= _DAY else self.clock.hhmm
        return [(t, label(t)) for t in tick_times(self.clock, self.v0, self.v1, step)]

    def corner_text(self) -> str:
        """The date in the corner: the day a tenth of the way into the view (a sliver of margin before midnight does not name the day before, a view that really
        crosses midnight names the earlier day, and the ruler the later one); the years of a view that spans more than one of them and more than two days."""
        first, last = self.clock.local(self.v0).year, self.clock.local(self.v1).year
        if first != last and self.v1 - self.v0 > 2 * _DAY:
            return f"{first} to {last}"
        return self.clock.full_day(self.v0 + (self.v1 - self.v0) / 10.0)

    def hover_text(self, x: float, y: float) -> str:
        """What is under the pointer: the source with its local start and end, the walk, a suggestion; "" over nothing."""
        p, source = self.participant, self.lane_at(y)
        if p is None or source is None:
            return ""
        name, info, r = SOURCE_NAMES[source], p.sources.get(source), self.plot_rect()
        if x < r.left():
            detail = info.detail if info is not None else ""
            return f"{name}\n{detail}" if detail else name
        if x > r.right():
            return ""
        point = QPointF(x, y)
        for s_source, shift, text, box in self.ghost_labels():
            if s_source == source and box.contains(point):
                spans = [s for src, sh, group in self.ghosts if src == source and sh == shift for s in group]
                return self._ghost_tip(name, shift, *_extent([s for s in spans if s.kind != "worn"] or spans))
        under = [(s, q) for s, q in self.span_rects(source) if q.left() - 2.0 <= x <= q.right() + 2.0]
        ghosts = [(shift, s) for shift, s, q in self.ghost_rects(source) if q.left() - 2.0 <= x <= q.right() + 2.0]
        if source == "wrist":                                   # the two bars of the wristband: the one the pointer is on (the thin line is the lower one)
            low = y >= self._bar(source, "worn")[0] - 2.0
            under.sort(key=lambda item: (item[0].kind == "worn") != low)
            ghosts.sort(key=lambda item: (item[1].kind == "worn") != low)
        lines = []
        if under:
            span = under[0][0]
            what = {"data": " (heart rate)", "worn": " (on the wrist)"}.get(span.kind, "") if source == "wrist" else ""
            lines.append(f"{name}{what}: {self.clock.range_text(span.start_s, span.end_s)} ({duration_text(span.end_s - span.start_s)})")
        if ghosts:
            shift, span = ghosts[0]
            lines.append(self._ghost_tip(name, shift, span.start_s, span.end_s))
        if lines:
            return "\n".join(lines)
        walk = self.walk_rect()
        if walk is not None and walk.left() <= x <= walk.right():
            return f"Walk (from the phone GPS): {self.clock.range_text(p.walk.start_s, p.walk.end_s)}\n{name}: no data at {self.clock.hhmm(self.time_at(x))}"
        return f"{name}: no data at {self.clock.hhmm(self.time_at(x))}"

    def _ghost_tip(self, name: str, shift: int, start: float, end: float) -> str:
        return f"{name} if shifted by {shift_text(shift)}: {self.clock.range_text(start, end)}\nA suggestion only: nothing is changed."

    # ------------------------------------------------------------------------------------------------------------------------------ sizes
    def sizeHint(self) -> QSize:
        return QSize(760, RULER_H + WANTED_LANE_H * len(SOURCES) + BOTTOM_PAD)

    def minimumSizeHint(self) -> QSize:
        return QSize(420, RULER_H + MIN_LANE_H * len(SOURCES) + BOTTOM_PAD)

    # ------------------------------------------------------------------------------------------------------------------------------ painting
    def paintEvent(self, _event) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(t.panel))
        if self.participant is None:
            p.setPen(QColor(t.text_dim))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No participant is selected.")
        else:
            self._paint_participant(p, t)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(t.accent_text), 2))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 5, 5)
        p.end()

    def _paint_participant(self, p: QPainter, t: theme.Tokens) -> None:
        r, small = self.plot_rect(), _font(self.font(), theme.FONT_PX["small"])
        caption, bold = _font(self.font(), theme.FONT_PX["caption"], True), _font(self.font(), theme.FONT_PX["small"], True)
        for i, source in enumerate(SOURCES):                                      # the lanes
            lane = self.lane_rect(source)
            if i % 2 == 0:
                p.fillRect(QRectF(0, lane.top(), self.width(), lane.height()), QColor(theme.mix(t.panel, t.text, 0.035)))
        walk = self.walk_rect()
        if walk is not None:
            p.fillRect(walk, QColor(*theme.with_alpha(t.accent, 0.17)))
        # the grid and the ruler
        ticks, last_right = self.ticks(), -1e9
        fm = QFontMetrics(small)
        p.setFont(small)
        for when, label in ticks:
            x = self.x_of(when)
            p.setPen(QPen(QColor(t.grid), 1))
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            w = fm.horizontalAdvance(label)
            left = min(max(x - w / 2.0, r.left()), self.width() - w - 2.0)
            if left > last_right + 6.0:
                p.setPen(QColor(t.text_dim))
                p.drawText(QRectF(left, RULER_H - 18.0, w + 1.0, 16.0), Qt.AlignmentFlag.AlignCenter, label)
                last_right = left + w
        p.setPen(QPen(QColor(t.border_strong), 1))
        p.drawLine(QPointF(0, r.top()), QPointF(self.width(), r.top()))
        # the corner: the date that is looked at and which clock the times are
        p.setFont(bold)
        p.setPen(QColor(t.text))
        p.drawText(QRectF(10, 3, r.left() - 12, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.corner_text())
        p.setFont(small)
        p.setPen(QColor(t.text_dim))
        p.drawText(QRectF(10, RULER_H - 18.0, r.left() - 12, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   "UTC times" if self.clock.zone == "UTC" else "local time")
        top_line: list = []                                                       # what the upper line of the ruler holds already
        if walk is not None:
            for x in (self.x_of(self.participant.walk.start_s), self.x_of(self.participant.walk.end_s)):
                if r.left() <= x <= r.right():
                    p.setPen(QPen(QColor(t.accent_text), 1.4))
                    p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            words = f"Walk {self.clock.range_text(self.participant.walk.start_s, self.participant.walk.end_s)}"
            p.setFont(caption)
            w = QFontMetrics(caption).horizontalAdvance(words) + 6.0
            if w > walk.width():
                words, w = "Walk", QFontMetrics(caption).horizontalAdvance("Walk") + 6.0
            box = QRectF(min(max(walk.center().x() - w / 2.0, r.left()), r.right() - w), 3.0, w, 14.0)
            p.setPen(QColor(t.accent_text))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, words)
            top_line.append(box)
        previous = self.clock.local(self.v0).date()
        p.setFont(caption)
        for when, _label in (ticks if self._step() < _DAY else []):               # a new day is named above its first tick (dated ticks need no second name)
            date = self.clock.local(when).date()
            if date != previous:
                previous = date
                words = self.clock.day(when)
                w = QFontMetrics(caption).horizontalAdvance(words) + 6.0
                box = QRectF(min(max(self.x_of(when) - w / 2.0, r.left()), r.right() - w), 3.0, w, 14.0)
                if not any(box.intersects(o) for o in top_line):
                    p.setPen(QColor(t.text))
                    p.drawText(box, Qt.AlignmentFlag.AlignCenter, words)
                    top_line.append(box)
        # the names, the stretches, the suggestions, the notes
        for source in SOURCES:
            lane = self.lane_rect(source)
            p.setFont(bold)
            p.setPen(QColor(t.text))
            p.drawText(QRectF(10, lane.top(), r.left() - 12, lane.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, SOURCE_NAMES[source])
            colour = QColor(source_colour(t, source))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(colour)
            for _span, q in self.span_rects(source):
                p.drawRoundedRect(q, min(3.0, q.width() / 2.0), 2.0)
            for _shift, _span, q in self.ghost_rects(source):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(colour, Qt.BrushStyle.BDiagPattern))
                p.drawRect(q)
                for _own, bar in self.span_rects(source):                         # on the source's own bar, stripes of the same colour would not be seen
                    both = q.intersected(bar)
                    if not both.isEmpty():
                        p.setBrush(QBrush(QColor(t.panel), Qt.BrushStyle.BDiagPattern))
                        p.drawRect(both)
                pen = QPen(QColor(t.text), 1.2, Qt.PenStyle.DashLine)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(q.adjusted(0.5, 0.5, -0.5, -0.5))
        p.setFont(small)
        p.setPen(QColor(t.text_dim))
        for _source, text, box in self.lane_notes():
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        p.setFont(caption)
        for _source, _shift, text, box in self.ghost_labels():
            p.setPen(QPen(QColor(t.border_strong), 1))
            p.setBrush(QColor(t.raised))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor(t.text))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    # ------------------------------------------------------------------------------------------------------------------------------ mouse and keys
    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.ToolTip:
            text = self.hover_text(ev.pos().x(), ev.pos().y())
            if text:
                QToolTip.showText(ev.globalPos(), _tip(text), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(ev)

    def wheelEvent(self, ev) -> None:
        d = ev.angleDelta()
        if d.x() != 0 or (ev.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            notches = (d.x() or d.y()) / 120.0
            self.pan(-notches * 0.1 * (self.v1 - self.v0))
        elif d.y() != 0:
            self.zoom(0.8 ** (d.y() / 120.0), self.time_at(ev.position().x()))
        ev.accept()

    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton:
            self._drag = (ev.position().x(), self.v0, self.v1)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:
        if self._drag is None:
            super().mouseMoveEvent(ev)
            return
        x, a, b = self._drag
        seconds = -(ev.position().x() - x) / self.plot_rect().width() * (b - a)
        self.set_view(*pan_view(a, b, seconds, self.lo, self.hi))

    def mouseReleaseEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton and self._drag is not None:
            self._drag = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            ev.accept()
            return
        super().mouseReleaseEvent(ev)

    def keyPressEvent(self, ev) -> None:
        key, mods = ev.key(), ev.modifiers()
        if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            super().keyPressEvent(ev)
            return
        share = 0.5 if mods & Qt.KeyboardModifier.ShiftModifier else 0.1
        if key == Qt.Key.Key_Left:
            self.pan(-share * (self.v1 - self.v0))
        elif key == Qt.Key.Key_Right:
            self.pan(share * (self.v1 - self.v0))
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom(0.8)
        elif key in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore):
            self.zoom(1.25)
        elif key == Qt.Key.Key_Home:
            self.show_whole_day()
            self.viewChosen.emit(True)
        elif key == Qt.Key.Key_W:
            self.show_walk()
            self.viewChosen.emit(False)
        else:
            super().keyPressEvent(ev)
            return
        ev.accept()
