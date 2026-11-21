"""The scene video view: draws the picture letterboxed on a dark well, the gaze point as a ring at the gaze sample of the picture's time, an optional short fading
trail behind it, and the frame number and time small in a corner. Any number of views may listen to one `Controller` (one decoder): each draws the same picture
object (a QImage is shared, not copied).

Gaze positions are in the pixel frame of the scene video (`rec.width` x `rec.height`: gazewake takes the video's size as the gaze reference, as the browser viewer
does; for a Neon export the video is the 1600 x 1200 scene camera). They are mapped through the fraction of that frame onto the picture rectangle, so the ring lies on the
same place at any window size. A made-up export whose gaze table lies outside its (smaller) video shows no ring inside the picture.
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
        self.setMinimumSize(240, 160)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        controller.frameShown.connect(self.set_frame)
        controller.overlayChanged.connect(self.update)
        if thememgr is not None:
            thememgr.changed.connect(self.update)
        if controller.current is not None:                           # a view that joins late shows the picture that is on screen now
            self.set_frame(*controller.current)

    def sizeHint(self) -> QSize:
        return QSize(640, 480)

    # ---- state
    def set_frame(self, index: int, image: QImage, time_ms: float) -> None:
        self.frame_index, self.image, self.time_ms = index, image, time_ms
        self.update()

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
        p.setPen(QPen(QColor(255, 255, 255, 28), 1))                 # a hairline round the picture
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r.adjusted(-0.5, -0.5, 0.5, 0.5))
        p.setClipRect(r)
        if self.ctl.show_trail:
            self._draw_trail(p)
        if self.ctl.show_gaze:
            self._draw_ring(p, r)
        p.setClipping(False)
        self._draw_readout(p, r, t)
        p.end()

    def _draw_trail(self, p: QPainter) -> None:
        pts = self.trail_points()
        if len(pts) < 2:
            return
        col = QColor(theme.current().gaze_trail if theme.current().dark else "#33d0e0")
        n = len(pts) - 1
        jump = 0.16 * self.picture_rect().width()                    # a longer step is a saccade: no line is drawn across it
        for i in range(n):
            if abs(pts[i + 1].x() - pts[i].x()) + abs(pts[i + 1].y() - pts[i].y()) > jump:
                continue
            a = (i + 1) / n
            c = QColor(col)
            c.setAlphaF(0.12 + 0.78 * a)
            halo = QColor(0, 0, 0, round(70 * a))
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
        ring = QColor("#ff7a2f")
        if blink:
            ring.setAlphaF(0.55)
        dash = Qt.PenStyle.DashLine if blink else Qt.PenStyle.SolidLine
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 150), 6.0))                    # a dark halo so the ring stays visible on any picture
        p.drawEllipse(centre, radius, radius)
        pen = QPen(ring, 3.0, dash)
        p.setPen(pen)
        p.drawEllipse(centre, radius, radius)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))
        p.drawEllipse(centre, 4.6, 4.6)
        p.setBrush(QColor("#fff1e0"))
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
        p.setBrush(QColor(8, 13, 22, 175))
        p.drawRoundedRect(box, theme.RADIUS["s"], theme.RADIUS["s"])
        p.setPen(QColor("#eaf0f8"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def grab_text(self) -> str:
        """For the selftest: what the view says it shows."""
        return f"{self.title} frame {self.frame_index} {format_time(self.time_ms)}"
