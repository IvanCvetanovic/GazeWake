"""The scene video view: draws the picture letterboxed on a dark well, the gaze point as a ring at the gaze sample of the picture's time, an optional short fading
trail behind it, and the frame number and time small in a corner. Any number of views may listen to one `Controller` (one decoder): each draws the same picture
object (a QImage is shared, not copied).

Gaze positions are in the pixel frame of the scene video (`rec.width` x `rec.height`: gazewake takes the video's size as the gaze reference, as the browser viewer
does; for a Neon export the video is the 1600 x 1200 scene camera). They are mapped through the fraction of that frame onto the picture rectangle, so the ring lies on the
same place at any window size. A made-up export whose gaze table lies outside its (smaller) video shows no ring inside the picture.

Every colour that is drawn on the video (ring, centre dot, trail, halo, the readout and its box, the hairline round the picture) is a token of the theme
(`theme.Tokens.video_*`, `theme.VIDEO_*_ALPHA`), chosen to be seen on a black, a white or an empty picture; nothing in this file is a colour of its own.
A player that says a picture cannot be shown (`Controller.pictureUnavailable`) makes the view say so instead of keeping the picture before it.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import theme
from .scale import fit_rect, format_time

__all__ = ["VideoView"]


class VideoView(QWidget):
    def __init__(self, controller, thememgr=None, parent: QWidget | None = None, title: str = ""):
        super().__init__(parent)
        self.ctl = controller
        self.title = title
        self.image: QImage | None = None
        self.frame_index = -1
        self.time_ms = 0.0
        self.unavailable: tuple[int, str] | None = None             # (index, reason) of a picture the player could not show, until the next picture arrives
        self.setMinimumSize(240, 160)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        controller.frameShown.connect(self.set_frame)
        controller.overlayChanged.connect(self.update)
        controller.pictureUnavailable.connect(self.set_unavailable)
        if thememgr is not None:
            thememgr.changed.connect(self.update)
        if controller.current is not None:                           # a view that joins late shows the picture that is on screen now
            self.set_frame(*controller.current)

    def sizeHint(self) -> QSize:
        return QSize(640, 480)

    # ---- state
    def set_frame(self, index: int, image: QImage, time_ms: float) -> None:
        self.frame_index, self.image, self.time_ms = index, image, time_ms
        self.unavailable = None
        self.update()

    def set_unavailable(self, index: int, reason: str = "") -> None:
        """The player cannot show picture `index`: say so over the last picture instead of pretending that it is the one asked for."""
        self.unavailable = (int(index), reason or "This picture cannot be shown.")
        self.update()

    def overlay_colours(self) -> dict:
        """The colours that are drawn on the video now, as '#rrggbb' (from the current theme; the tests and the self test read them)."""
        t = theme.current()
        return {"ring": QColor(t.video_ring).name(), "ring_core": QColor(t.video_ring_core).name(), "trail": QColor(t.video_trail).name(), "text": QColor(t.video_text).name(),
                "text_bg": QColor(t.video_text_bg).name(), "halo": QColor(t.video_halo).name(), "edge": QColor(t.video_edge).name()}

    @staticmethod
    def _with_alpha(hex_colour: str, alpha: float) -> QColor:
        c = QColor(hex_colour)
        c.setAlphaF(max(0.0, min(1.0, alpha)))
        return c

    def picture_rect(self) -> QRectF:
        """Where the picture lies inside the widget (letterboxed, centred)."""
        if self.image is None:
            return QRectF()
        x, y, w, h = fit_rect(self.width(), self.height(), self.image.width(), self.image.height())
        return QRectF(x, y, w, h)

    def map_gaze(self, gx: float, gy: float) -> QPointF:
        """A scene-camera pixel position of the gaze table as a point of this widget."""
        r = self.picture_rect()
        rec = self.ctl.rec
        return QPointF(r.x() + gx / rec.width * r.width(), r.y() + gy / rec.height * r.height())

    def gaze_point(self):
        """(QPointF in this widget, blink) of the gaze sample that belongs to the picture shown, or None when there is none or it is empty."""
        if self.image is None or self.frame_index < 0:
            return None
        g = self.ctl.rec.gaze_at(self.ctl.frame_time(self.frame_index))
        if g is None:
            return None
        x, y, worn, blink = g
        if not (x == x and y == y) or not worn:
            return None
        return self.map_gaze(x, y), blink

    def trail_points(self) -> list:
        """The gaze samples of the last TRAIL_MS before the picture, thinned to about 48 points, as widget points (oldest first)."""
        from .controller import TRAIL_MS
        rec, t = self.ctl.rec, self.ctl.frame_time(self.frame_index)
        gz = rec.gaze
        b = rec.gaze_index_at(t)
        if b is None:
            return []
        a = rec.gaze_index_at(t - TRAIL_MS)
        a = 0 if a is None else a
        stride = max(1, (b - a) // 48)
        pts = []
        for i in range(a, b + 1, stride):
            x, y = gz.x[i], gz.y[i]
            if x == x and y == y and gz.worn[i]:
                pts.append(self.map_gaze(x, y))
        return pts

    # ---- painting
    def paintEvent(self, _event) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(t.video_bg))
        if self.image is None:
            p.setPen(QColor(t.text_faint))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Waiting for the first picture")
            p.end()
            return
        r = self.picture_rect()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, r.width() < self.image.width())
        p.drawImage(r, self.image)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        p.setPen(QPen(self._with_alpha(t.video_edge, theme.VIDEO_EDGE_ALPHA), 1))     # a hairline round the picture
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r.adjusted(-0.5, -0.5, 0.5, 0.5))
        p.setClipRect(r)
        if self.ctl.show_trail:
            self._draw_trail(p)
        if self.ctl.show_gaze:
            self._draw_ring(p, r)
        p.setClipping(False)
        self._draw_readout(p, r, t)
        if self.unavailable is not None:
            self._draw_unavailable(p, r, t)
        p.end()

    def _draw_trail(self, p: QPainter) -> None:
        pts = self.trail_points()
        if len(pts) < 2:
            return
        t = theme.current()
        col = QColor(t.video_trail)
        n = len(pts) - 1
        jump = 0.16 * self.picture_rect().width()                    # a longer step is a saccade: no line is drawn across it
        for i in range(n):
            if abs(pts[i + 1].x() - pts[i].x()) + abs(pts[i + 1].y() - pts[i].y()) > jump:
                continue
            a = (i + 1) / n
            c = QColor(col)
            c.setAlphaF(0.12 + 0.78 * a)
            halo = self._with_alpha(t.video_halo, 0.27 * a)
            p.setPen(QPen(halo, 2.0 + 3.0 * a, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(pts[i], pts[i + 1])
            p.setPen(QPen(c, 1.0 + 2.2 * a, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(pts[i], pts[i + 1])

    def _draw_ring(self, p: QPainter, r: QRectF) -> None:
        gp = self.gaze_point()
        if gp is None:
            return
        centre, blink = gp
        radius = max(9.0, min(26.0, r.width() * 0.026))
        t = theme.current()
        ring = QColor(t.video_ring)
        if blink:
            ring.setAlphaF(0.55)
        dash = Qt.PenStyle.DashLine if blink else Qt.PenStyle.SolidLine
        p.setBrush(Qt.BrushStyle.NoBrush)
        halo = self._with_alpha(t.video_halo, theme.VIDEO_HALO_ALPHA)
        p.setPen(QPen(halo, 6.0))                                    # a dark halo so the ring stays visible on any picture
        p.drawEllipse(centre, radius, radius)
        pen = QPen(ring, 3.0, dash)
        p.setPen(pen)
        p.drawEllipse(centre, radius, radius)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(centre, 4.6, 4.6)
        p.setBrush(QColor(t.video_ring_core))
        p.drawEllipse(centre, 3.2, 3.2)

    def _draw_readout(self, p: QPainter, r: QRectF, t: theme.Tokens) -> None:
        f = QFont(self.font())
        f.setPixelSize(theme.FONT_PX["caption"])
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        text = f"frame {self.frame_index:,}  ·  {format_time(self.time_ms)}"
        if self.title:
            text = f"{self.title}  ·  {text}"
        gp = self.gaze_point()
        if gp is not None and gp[1]:
            text += "  ·  blink"
        fm = QFontMetrics(f)
        pad_x, pad_y, margin = 8, 4, 8
        box = QRectF(r.left() + margin, r.top() + margin, fm.horizontalAdvance(text) + 2 * pad_x, fm.height() + 2 * pad_y)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._with_alpha(t.video_text_bg, theme.VIDEO_TEXT_BG_ALPHA))
        p.drawRoundedRect(box, theme.RADIUS["s"], theme.RADIUS["s"])
        p.setPen(QColor(t.video_text))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_unavailable(self, p: QPainter, r: QRectF, t: theme.Tokens) -> None:
        index, reason = self.unavailable
        f = QFont(self.font())
        f.setPixelSize(theme.FONT_PX["body"])
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        text = f"Picture {index:,} cannot be shown. {reason}"
        fm = QFontMetrics(f)
        w = min(r.width() - 24, fm.horizontalAdvance(text) + 24)
        box = QRectF(r.center().x() - w / 2.0, r.bottom() - fm.height() - 28, w, fm.height() + 14)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._with_alpha(t.video_text_bg, 0.92))
        p.drawRoundedRect(box, theme.RADIUS["s"], theme.RADIUS["s"])
        p.setPen(QColor(t.video_text))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, fm.elidedText(text, Qt.TextElideMode.ElideRight, int(w - 16)))

    def grab_text(self) -> str:
        """For the selftest: what the view says it shows."""
        return f"{self.title} frame {self.frame_index} {format_time(self.time_ms)}"
