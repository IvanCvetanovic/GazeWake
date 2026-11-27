"""The small panels: the dock title bar, the signals list (check rows) and the playback bar. All look and colour come from `theme`."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QFont, QFontMetrics, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import (QButtonGroup, QDockWidget, QFrame, QHBoxLayout, QLabel, QMenu, QScrollArea, QSizePolicy, QSlider, QStyle, QToolButton, QVBoxLayout,
                               QWidget)

from . import icons, theme
from .controller import INTERVAL_KEYS, SPEEDS
from .scale import format_time

__all__ = ["DockTitleBar", "CheckRow", "SignalsPanel", "PlaybackBar", "PanelBody", "tool_button"]


def tool_button(icon_name: str, tip: str, size: int = 28, icon_px: int = 16, colour: str | None = None, **props) -> QToolButton:
    b = QToolButton()
    b.setIcon(icons.icon(icon_name, colour))
    b.setIconSize(QSize(icon_px, icon_px))
    b.setFixedSize(size, size)
    b.setToolTip(tip)
    b.setAutoRaise(False)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    for k, v in props.items():
        b.setProperty(k, v)
    return b


class PanelBody(QWidget):
    """A dock's content on the panel colour (a plain QWidget does not paint a style sheet background unless asked to)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("PanelBody")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)


class DockTitleBar(QWidget):
    """The title bar of a dock: the title, a button that floats or re-docks the panel (the undock icon) and a close button. A dock with this widget draws its
    own frame when it floats (so it matches the theme instead of the operating system's title bar). Dragging the bar still moves the dock (it passes the mouse
    events on to the dock), and a double click floats or docks it. The compact layout of a small screen makes every bar slimmer (`set_compact`)."""

    NORMAL_H, COMPACT_H = 32, 24

    def set_compact(self, compact: bool) -> None:
        """A slimmer bar (24 instead of 32 pixels) for the compact layout: three docked panels one above the other give back 24 pixels of height on a small screen."""
        self.setFixedHeight(self.COMPACT_H if compact else self.NORMAL_H)

    def __init__(self, dock: QDockWidget):
        super().__init__(dock)
        self.dock = dock
        self.setObjectName("DockTitle")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(self.NORMAL_H)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(theme.SPACING[2], 0, theme.SPACING[0] + 2, 0)
        lay.setSpacing(2)
        self.label = QLabel(dock.windowTitle())
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay.addWidget(self.label, 1)
        self.float_btn = tool_button("undock", "", 24, 15, flat=True)
        self.close_btn = tool_button("close", "Hide this panel (View menu shows it again)", 24, 14, flat=True)
        self.float_btn.clicked.connect(lambda: dock.setFloating(not dock.isFloating()))
        self.close_btn.clicked.connect(dock.close)
        lay.addWidget(self.float_btn)
        lay.addWidget(self.close_btn)
        dock.windowTitleChanged.connect(self.label.setText)
        dock.topLevelChanged.connect(self._floating_changed)
        self._floating_changed(dock.isFloating())

    def _floating_changed(self, floating: bool) -> None:
        self.float_btn.setToolTip("Put this panel back into the window" if floating else "Float this panel as its own window")


class CheckRow(QWidget):
    """One line of the signals list: a check box, the colour of the signal, its name and its unit. Click, or Space when it has the focus, to toggle."""

    toggled = Signal(str, bool)

    def __init__(self, key: str, text: str, colour_of, unit: str = "", checked: bool = False, lane: bool = False, parent: QWidget | None = None):
        """`colour_of(tokens)` gives the colour of the signal for the current theme."""
        super().__init__(parent)
        self.key, self.text, self.colour_of, self.unit, self.lane = key, text, colour_of, unit, lane
        self._checked = checked
        self._hover = False
        self.setFixedHeight(30)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setToolTip(f"Show or hide {text}")
        self.setAccessibleName(text)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, on: bool) -> None:
        if on != self._checked:
            self._checked = on
            self.update()

    def sizeHint(self) -> QSize:
        return QSize(200, 30)

    def _flip(self) -> None:
        self._checked = not self._checked
        self.update()
        self.toggled.emit(self.key, self._checked)

    def event(self, ev: QEvent) -> bool:
        if ev.type() == QEvent.Type.ShortcutOverride and isinstance(ev, QKeyEvent) and ev.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return):
            ev.accept()                                            # a focused row keeps Space for itself (elsewhere Space is play and pause)
            return True
        if ev.type() == QEvent.Type.HoverEnter:
            self._hover = True
            self.update()
        elif ev.type() == QEvent.Type.HoverLeave:
            self._hover = False
            self.update()
        return super().event(ev)

    def mouseReleaseEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton and self.rect().contains(ev.position().toPoint()):
            self._flip()

    def keyPressEvent(self, ev) -> None:
        if ev.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return):
            self._flip()
        else:
            super().keyPressEvent(ev)

    def focusInEvent(self, ev) -> None:
        super().focusInEvent(ev)
        self.update()

    def focusOutEvent(self, ev) -> None:
        super().focusOutEvent(ev)
        self.update()

    def paintEvent(self, _ev) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(2, 1, -2, -1)
        if self._hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t.hover))
            p.drawRoundedRect(r, theme.RADIUS["m"], theme.RADIUS["m"])
        if self.hasFocus():
            p.setPen(QPen(QColor(t.accent_text), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, theme.RADIUS["m"], theme.RADIUS["m"])
        cy = self.height() / 2.0
        box = QRectF(r.left() + 8, cy - 8, 16, 16)
        if self._checked:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(t.accent))
            p.drawRoundedRect(box, 4.5, 4.5)
            p.setPen(QPen(QColor(t.on_accent), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline([QPointF(box.left() + 4, cy + 0.5), QPointF(box.left() + 7, cy + 3.5), QPointF(box.left() + 12.2, cy - 3.2)])
        else:
            p.setPen(QPen(QColor(t.text_faint), 1.5))
            p.setBrush(QColor(t.panel))
            p.drawRoundedRect(box.adjusted(0.75, 0.75, -0.75, -0.75), 4, 4)
        colour = QColor(self.colour_of(t))
        if self.lane:
            sw = QRectF(box.right() + 10, cy - 3.5, 16, 7)
        else:
            sw = QRectF(box.right() + 10, cy - 5, 10, 10)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour if self._checked else QColor(t.border_strong))
        p.drawRoundedRect(sw, 2.5, 2.5)
        base = QFont(self.font())
        base.setPixelSize(theme.FONT_PX["body"])
        p.setFont(base)
        fm = QFontMetrics(base)
        x = sw.right() + 8
        unit_w = QFontMetrics(self._small(base)).horizontalAdvance(self.unit) + 12 if self.unit else 0
        text = fm.elidedText(self.text, Qt.TextElideMode.ElideRight, int(r.right() - x - unit_w - 6))
        p.setPen(QColor(t.text if self._checked else t.text_dim))
        p.drawText(QPointF(x, cy + fm.ascent() / 2.0 - 1), text)
        if self.unit:
            p.setFont(self._small(base))
            p.setPen(QColor(t.text_faint))
            p.drawText(QRectF(r.left(), 0, r.width() - 8, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, self.unit)
        p.end()

    @staticmethod
    def _small(base: QFont) -> QFont:
        f = QFont(base)
        f.setPixelSize(theme.FONT_PX["caption"])
        return f


class SignalsPanel(PanelBody):
    """The list of everything the timeline can show, with check boxes: every signal track of the recording (grouped by source) and the fixation, saccade and
    blink lanes. Toggling a row shows or hides it in the timeline (through the controller, so every view agrees)."""

    chosen = Signal(str, bool)                                 # the person ticked or unticked a row: the track or lane id, and whether it is ticked

    def __init__(self, controller, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctl = controller
        self.rows: dict[str, CheckRow] = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, theme.SPACING[1], 0, 0)
        outer.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(theme.SPACING[2], 0, theme.SPACING[2], theme.SPACING[1])
        self.count = QLabel()
        self.count.setProperty("role", "caption")
        head.addWidget(self.count)
        head.addStretch(1)
        outer.addLayout(head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._build()
        outer.addWidget(self.scroll, 1)
        controller.visibleChanged.connect(self.sync)
        if hasattr(controller, "tracksChanged"):
            controller.tracksChanged.connect(self.refresh)                      # a track came (the phone speed of a GPS route that was read) or went
        if thememgr is not None:
            thememgr.changed.connect(self.update)
        self.sync()

    def _build(self) -> None:
        """The rows of every track of the controller (grouped) and of the lanes, in a new body that replaces the old one in the scroll area."""
        controller = self.ctl
        self.rows.clear()
        inner = PanelBody()
        v = QVBoxLayout(inner)
        v.setContentsMargins(theme.SPACING[0], 0, theme.SPACING[0], theme.SPACING[2])
        v.setSpacing(0)
        groups: dict[str, list] = {}
        for i, td in enumerate(controller.tracks):
            groups.setdefault(td.group or "Signals", []).append((i, td))
        for name, items in groups.items():
            v.addWidget(self._group_label(name))
            for i, td in items:
                self._add(v, CheckRow(td.id, td.label, lambda t, i=i: t.series[i % len(t.series)], td.unit, controller.is_visible(td.id)), td.id)
        v.addWidget(self._group_label("Events"))
        for key, name, attr in (("fixations", "Fixations", "lane_fixation"), ("saccades", "Saccades", "lane_saccade"), ("blinks", "Blinks", "lane_blink")):
            n = len(getattr(controller.rec, key).t0_ms)
            self._add(v, CheckRow(key, name, lambda t, attr=attr: getattr(t, attr), f"{n:,}", controller.is_visible(key), lane=True), key)
        v.addStretch(1)
        self.scroll.setWidget(inner)                                            # (the scroll area deletes the body it had)

    def refresh(self) -> None:
        """The tracks of the controller changed: the rows are made again (the place in the list is kept), and what is ticked is what the controller says."""
        at = self.scroll.verticalScrollBar().value()
        self._build()
        self.sync()
        self.scroll.verticalScrollBar().setValue(at)

    def _group_label(self, name: str) -> QLabel:
        lab = QLabel(name.upper())
        lab.setProperty("role", "caption")
        lab.setContentsMargins(theme.SPACING[2], theme.SPACING[2], 0, theme.SPACING[0])
        f = lab.font()
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108)
        f.setWeight(QFont.Weight.DemiBold)
        lab.setFont(f)
        return lab

    def _add(self, layout: QVBoxLayout, row: CheckRow, key: str) -> None:
        self.rows[key] = row
        row.toggled.connect(self.ctl.set_visible)
        row.toggled.connect(self.chosen)                       # (a row says `toggled` only when the person flips it, never for setChecked)
        layout.addWidget(row)

    def sync(self) -> None:
        shown = 0
        for key, row in self.rows.items():
            on = self.ctl.is_visible(key)
            row.setChecked(on)
            shown += on
        self.count.setText(f"{shown} of {len(self.rows)} shown")


class _JumpSlider(QSlider):
    """A slider whose click jumps to the clicked place (the default pages by one step) and then follows the drag."""

    def _value_at(self, x: float) -> int:
        span = max(1, self.width() - 16)
        return QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), int(min(max(x - 8, 0), span)), span)

    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self.setSliderPosition(self._value_at(ev.position().x()))
            ev.accept()
        else:
            super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:
        if self.isSliderDown():
            self.setSliderPosition(self._value_at(ev.position().x()))
            ev.accept()
        else:
            super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.setSliderDown(False)
            ev.accept()
        else:
            super().mouseReleaseEvent(ev)


class PlaybackBar(PanelBody):
    """Play or pause, step one frame back or forward, a slider over the frames, the time and frame readout and the speed (0.25 to 2 times).

    The bar shrinks gracefully. While it is wide enough for everything it shows the five speed chips and the frame number ("frame 1,234 / 20,000"). Narrower than
    that (`wide_need`, about 700 logical pixels) the chips become ONE button with a menu of the speeds, and the frame number moves into the tooltip of the time (the
    labels keep their text, so nothing that reads them changes); play, the two steps, the time, the slider and the speed always stay. Its minimum width is that of the
    narrow form (`NARROW_MIN_W`, measured, about 480), so a window can be as narrow as the other panels allow (a 1280 x 720 screen at 200 % is 640 logical pixels)."""

    speedChosen = Signal(float)                                # the person chose a speed here (a chip or the menu)

    def __init__(self, controller, thememgr=None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("TransportBar")
        self.ctl = controller
        self._narrow = False
        s = theme.SPACING
        lay = QHBoxLayout(self)
        lay.setContentsMargins(s[2], s[1], s[2], s[1])
        lay.setSpacing(s[1])
        self.play_btn = tool_button("play", "Play (Space)", 40, 20, colour="on_accent", primary=True)
        self.back_btn = tool_button("step_back", "One frame back (Left)", 32, 18)
        self.fwd_btn = tool_button("step_forward", "One frame forward (Right)", 32, 18)
        lay.addWidget(self.play_btn)
        lay.addWidget(self.back_btn)
        lay.addWidget(self.fwd_btn)
        lay.addSpacing(s[1])
        self.time_label = QLabel("0:00.000")
        self.time_label.setProperty("role", "readout")
        f = self.time_label.font()
        f.setPixelSize(theme.FONT_PX["title"])
        f.setWeight(QFont.Weight.DemiBold)
        self.time_label.setFont(f)
        self.total_label = QLabel(f"/ {format_time(controller.duration_ms)}")
        self.total_label.setProperty("role", "dim")
        lay.addWidget(self.time_label)
        lay.addWidget(self.total_label)
        lay.addSpacing(s[1])
        self.slider = _JumpSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, max(1, controller.n_frames - 1))
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.slider.setToolTip("Scrub through the frames")
        lay.addWidget(self.slider, 1)
        self.frame_label = QLabel()
        self.frame_label.setProperty("role", "dim")
        self.frame_label.setMinimumWidth(118)
        self.frame_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.frame_label)
        lay.addSpacing(s[1])
        self.seg = seg = QFrame()
        seg.setObjectName("Segmented")
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(3, 3, 3, 3)
        sl.setSpacing(2)
        self.speed_group = QButtonGroup(self)
        self.speed_group.setExclusive(True)
        self.speed_buttons: dict[float, QToolButton] = {}
        for sp in SPEEDS:
            b = QToolButton()
            b.setText(f"{sp:g}×")
            b.setCheckable(True)
            b.setChecked(sp == controller.speed)
            b.setProperty("chip", True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(f"Play at {sp:g} times the speed")
            b.clicked.connect(lambda _c=False, sp=sp: self._choose_speed(sp))
            self.speed_group.addButton(b)
            self.speed_buttons[sp] = b
            sl.addWidget(b)
        lay.addWidget(seg)
        self.speed_menu_btn = QToolButton()                                  # the speeds as one button with a menu: what the chips become when the bar is narrow
        self.speed_menu_btn.setProperty("flat", True)
        self.speed_menu_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.speed_menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.speed_menu_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.speed_menu_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.speed_menu_btn.setToolTip("Playing speed")
        self.speed_menu = QMenu(self.speed_menu_btn)
        self.speed_menu_group = QActionGroup(self.speed_menu)
        self.speed_actions: dict[float, QAction] = {}
        for sp in SPEEDS:
            a = self.speed_menu.addAction(f"{sp:g}\u00d7")
            a.setCheckable(True)
            a.setChecked(sp == controller.speed)
            a.triggered.connect(lambda _c=False, sp=sp: self._choose_speed(sp))
            self.speed_menu_group.addAction(a)
            self.speed_actions[sp] = a
        self.speed_menu_btn.setMenu(self.speed_menu)
        self.speed_menu_btn.setText(f"{controller.speed:g}\u00d7")
        self.speed_menu_btn.setMinimumWidth(52)
        lay.addWidget(self.speed_menu_btn)
        self.speed_menu_btn.hide()
        self.slider.setMinimumWidth(80)
        self.play_btn.clicked.connect(controller.toggle_play)
        self.back_btn.clicked.connect(lambda: controller.step(-1))
        self.fwd_btn.clicked.connect(lambda: controller.step(1))
        self.slider.sliderMoved.connect(controller.seek_frame)
        controller.positionChanged.connect(self.on_position)
        controller.playingChanged.connect(self.on_playing)
        controller.speedChanged.connect(self.on_speed)
        self._layout = lay
        self._set_narrow(True)                                              # measure the narrow form (what the minimum size is), then start wide
        self.NARROW_MIN_W = max(self._layout.minimumSize().width(), self.slider.minimumWidth() + 1)
        self._min_h = self._layout.minimumSize().height()
        self._set_narrow(False)
        self.on_position(controller.playhead_ms, controller.target_index)

    def _choose_speed(self, speed: float) -> None:
        self.ctl.set_speed(speed)
        self.speedChosen.emit(speed)

    # ---- the bar shrinks: the speeds become one menu button, the frame number moves into a tooltip
    def _set_narrow(self, narrow: bool) -> None:
        self._narrow = narrow
        self.seg.setVisible(not narrow)
        self.frame_label.setVisible(not narrow)
        self.speed_menu_btn.setVisible(narrow)

    def wide_need(self) -> int:
        """The width at which the whole bar (speed chips and frame number) fits: the narrow form's width plus what those two take and less what the menu button takes."""
        sp = self._layout.spacing()
        return (self.NARROW_MIN_W + self.seg.sizeHint().width() + sp + max(self.frame_label.minimumWidth(), self.frame_label.sizeHint().width()) + 2 * sp
                - self.speed_menu_btn.sizeHint().width() - sp)

    def is_narrow(self) -> bool:
        return self._narrow

    def minimumSizeHint(self) -> QSize:
        return QSize(self.NARROW_MIN_W, self._min_h)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        narrow = ev.size().width() < self.wide_need()
        if narrow != self._narrow:
            self._set_narrow(narrow)

    def on_position(self, ms: float, index: int) -> None:
        self.time_label.setText(format_time(ms))
        self.frame_label.setText(f"frame {index:,} / {self.ctl.n_frames:,}")
        self.time_label.setToolTip(self.frame_label.text())                  # (where the frame label is hidden, this is where the frame number is)
        if not self.slider.isSliderDown():
            self.slider.blockSignals(True)
            self.slider.setValue(index)
            self.slider.blockSignals(False)

    def on_playing(self, playing: bool) -> None:
        self.play_btn.setIcon(icons.icon("pause" if playing else "play", "on_accent"))
        self.play_btn.setToolTip("Pause (Space)" if playing else "Play (Space)")

    def on_speed(self, speed: float) -> None:
        b = self.speed_buttons.get(speed)
        if b is not None:
            b.setChecked(True)
        a = self.speed_actions.get(speed)
        if a is not None:
            a.setChecked(True)
        self.speed_menu_btn.setText(f"{speed:g}\u00d7")
