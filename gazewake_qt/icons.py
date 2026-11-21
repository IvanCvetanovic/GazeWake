"""Icons drawn from SVG path strings (no image files): play, pause, step, undock, close, theme, layout and the logo mark.

An icon is a `QIcon` with a `SvgIconEngine`: it paints the path at the size and device pixel ratio that are asked for, so it stays sharp on every screen, and it
reads its colour from the current theme tokens at paint time (normal: dim text, hover: text, disabled: faint, checked: accent text), so a theme change needs no new
icons. `icon(name, colour=...)` fixes the colour instead ("on_accent" for an icon on an accent fill).

    button.setIcon(icons.icon("play"));  button.setIcon(icons.icon("pause", colour="on_accent"))
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from . import theme

__all__ = ["PATHS", "icon", "SvgIconEngine", "render_pixmap", "logo_pixmap", "app_icon", "LOGO_SVG"]

# 24 x 24 grid, filled shapes. A path may be followed by a transform (mirroring) after a '|'.
PATHS = {
    "play": "M8 5.6v12.8a1 1 0 0 0 1.52.85l10.2-6.4a1 1 0 0 0 0-1.7L9.52 4.75A1 1 0 0 0 8 5.6z",
    "pause": "M7.5 5h2.6a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H7.5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zm6.4 0h2.6a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1h-2.6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z",
    "step_forward": "M5 6.3v11.4a1 1 0 0 0 1.55.83l8.2-5.7a1 1 0 0 0 0-1.66L6.55 5.47A1 1 0 0 0 5 6.3zM17 5h2.2a.8.8 0 0 1 .8.8v12.4a.8.8 0 0 1-.8.8H17z",
    "step_back": "M5 6.3v11.4a1 1 0 0 0 1.55.83l8.2-5.7a1 1 0 0 0 0-1.66L6.55 5.47A1 1 0 0 0 5 6.3zM17 5h2.2a.8.8 0 0 1 .8.8v12.4a.8.8 0 0 1-.8.8H17z|mirror",
    "close": "M6.4 5l5.6 5.6L17.6 5 19 6.4 13.4 12 19 17.6 17.6 19 12 13.4 6.4 19 5 17.6 10.6 12 5 6.4z",
    "undock": "M9.5 4H19a1 1 0 0 1 1 1v9.5a1 1 0 0 1-1 1H9.5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1zm.5 2v8h8V6zM4 9.5a1 1 0 0 1 1-1h1.8V10.5H6V18h7.5v-.8h2V19a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z",
    "theme": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm0 2a7 7 0 1 1 0 14 7 7 0 0 1 0-14zm0 2.4a4.6 4.6 0 0 0 0 9.2z",
    "layout": "M5 4h4.6a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1zm8.4 0H19a1 1 0 0 1 1 1v5.4a1 1 0 0 1-1 1h-5.6a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1zm0 9.6H19a1 1 0 0 1 1 1V19a1 1 0 0 1-1 1h-5.6a1 1 0 0 1-1-1v-4.4a1 1 0 0 1 1-1z",
    "map": "M12 3.2a6 6 0 0 0-6 6c0 4.3 5 10.2 5.4 10.7a.8.8 0 0 0 1.2 0C13 19.4 18 13.5 18 9.2a6 6 0 0 0-6-6zm0 8.4a2.4 2.4 0 1 1 0-4.8 2.4 2.4 0 0 1 0 4.8z",
    "signals": "M3 13h3.2l2.3-6.5a.8.8 0 0 1 1.5 0l3.8 11a.8.8 0 0 0 1.5 0l2.2-6.1a.8.8 0 0 1 .8-.5H21v1.6h-2.2l-1.9 5.2a2.4 2.4 0 0 1-4.5 0L9.3 9.7l-1.5 4.3a.8.8 0 0 1-.8.6H3z",
}

_LOGO_PARTS = ("""<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#21406b"/><stop offset="1" stop-color="#0a1322"/></linearGradient>"""
               """<linearGradient id="wake" gradientUnits="userSpaceOnUse" x1="151" y1="132" x2="36" y2="218"><stop offset="0" stop-color="#ff9a4d" stop-opacity="0.95"/>"""
               """<stop offset="0.45" stop-color="#3ccad6" stop-opacity="0.55"/><stop offset="1" stop-color="#3ccad6" stop-opacity="0"/></linearGradient>"""
               """<linearGradient id="ring" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ffb066"/><stop offset="1" stop-color="#ff7a2f"/></linearGradient></defs>"""
               """<rect width="256" height="256" rx="56" fill="url(#bg)"/>"""
               """<path d="M151.4 132.2 C145.4 176.2 84.0 184.0 36.0 218.0 C86.0 170.0 117.1 106.7 127.1 98.7 Z" fill="url(#wake)"/>"""
               """<circle cx="122.7" cy="141.3" r="6.5" fill="#fff1e0" fill-opacity="0.9"/><circle cx="97.2" cy="166.3" r="5" fill="#fff1e0" fill-opacity="0.6"/>"""
               """<circle cx="67.6" cy="191.8" r="3.5" fill="#fff1e0" fill-opacity="0.35"/>"""
               """<circle cx="166" cy="96" r="40" fill="none" stroke="url(#ring)" stroke-width="13"/><circle cx="166" cy="96" r="14" fill="#fff1e0"/>""")
LOGO_SVG = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256">{_LOGO_PARTS}</svg>'

_RENDERERS: dict = {}


def _svg(name: str, colour: str) -> str:
    path, _, flag = PATHS[name].partition("|")
    transform = ' transform="translate(24 0) scale(-1 1)"' if flag == "mirror" else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{path}" fill="{colour}" fill-rule="evenodd"{transform}/></svg>')


def _renderer(name: str, colour: str) -> QSvgRenderer:
    key = (name, colour)
    r = _RENDERERS.get(key)
    if r is None:
        r = _RENDERERS[key] = QSvgRenderer(QByteArray(_svg(name, colour).encode("utf-8")))
    return r


def _colour_for(mode, state, fixed: str | None) -> str:
    t = theme.current()
    if fixed:
        base = getattr(t, fixed, fixed)
        return base if mode != QIcon.Mode.Disabled else theme.mix(base, t.panel, 0.55)
    if mode == QIcon.Mode.Disabled:
        return t.text_faint
    if state == QIcon.State.On:
        return t.accent_text
    if mode in (QIcon.Mode.Active, QIcon.Mode.Selected):
        return t.text
    return t.text_dim


class SvgIconEngine(QIconEngine):
    """Paints one of PATHS at any size; the colour comes from the current theme (or is fixed by `colour`: a token name such as 'on_accent' or a '#rrggbb')."""

    def __init__(self, name: str, colour: str | None = None):
        super().__init__()
        self.name, self.fixed = name, colour

    def paint(self, painter: QPainter, rect, mode, state) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        _renderer(self.name, _colour_for(mode, state, self.fixed)).render(painter, QRectF(rect))
        painter.restore()

    def pixmap(self, size: QSize, mode, state) -> QPixmap:
        pm = QPixmap(size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        self.paint(p, pm.rect(), mode, state)
        p.end()
        return pm

    def clone(self) -> "SvgIconEngine":
        return SvgIconEngine(self.name, self.fixed)


def icon(name: str, colour: str | None = None) -> QIcon:
    if name not in PATHS:
        raise KeyError(f"no icon called {name!r}; the icons are {sorted(PATHS)}")
    return QIcon(SvgIconEngine(name, colour))


def render_pixmap(name: str, size: int, colour: str | None = None, dpr: float = 1.0) -> QPixmap:
    """A picture of an icon (for the selftest contact sheet and for painting)."""
    pm = SvgIconEngine(name, colour).pixmap(QSize(round(size * dpr), round(size * dpr)), QIcon.Mode.Normal, QIcon.State.Off)
    pm.setDevicePixelRatio(dpr)
    return pm


def logo_pixmap(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    QSvgRenderer(QByteArray(LOGO_SVG.encode("utf-8"))).render(p, QRectF(0, 0, size, size))
    p.end()
    return pm


def app_icon() -> QIcon:
    ic = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(logo_pixmap(size))
    return ic
