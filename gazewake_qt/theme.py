"""Design tokens and the look of the Qt front end: two themes (light, dark), one style sheet, one palette. Free of Qt at import time (only `build_palette`
imports PySide6, when it is called), so the tokens, the contrast rules and the style sheet text can be tested with the standard library alone.

The look in one paragraph: the dark theme is built from the deep blue of the project logo in three surface steps (window < panel < raised) with one accent, the
orange of the logo's gaze ring; the light theme is a soft cool grey (window) with white cards (panels) and the same accent. The accent is used as a FILL (buttons,
the play button, selections) with dark navy text on it, and, in the light theme, in a darker shade as TEXT or line colour (`accent_text`, `playhead`), because the
logo orange itself is too light for text on white. Data colours (signals, lanes) are a separate set and never the accent.

    t = tokens_for("dark")                 # a Tokens
    qss = build_stylesheet(t)              # the whole style sheet as text
    palette = build_palette(t)             # a QPalette (imports PySide6 here)
    contrast_ratio(t.text, t.panel)        # WCAG contrast, to keep the look readable (tests check it)
"""
from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Tokens", "LIGHT", "DARK", "THEME_CHOICES", "SPACING", "RADIUS", "FONT_PX", "tokens_for", "resolve", "current", "set_current", "mix", "with_alpha",
           "contrast_ratio", "relative_luminance", "build_stylesheet", "build_palette", "choose_font_family", "FONT_CANDIDATES", "rgba_css", "VIDEO_TEXT_BG_ALPHA",
           "VIDEO_HALO_ALPHA", "VIDEO_EDGE_ALPHA"]

SPACING = (4, 8, 12, 16)                              # the spacing scale: 4 / 8 / 12 / 16 px
RADIUS = {"s": 4, "m": 6, "l": 10}                    # corner radius in px
FONT_PX = {"caption": 11, "small": 12, "body": 13, "title": 15}     # font sizes in px
THEME_CHOICES = ("light", "dark", "system")           # what the person can choose
VIDEO_TEXT_BG_ALPHA = 0.69                            # the box behind the frame and time readout on the video (the picture shows through)
VIDEO_HALO_ALPHA = 0.80                               # the dark halo under the gaze ring and the trail, so that they stay visible on a white picture too
VIDEO_EDGE_ALPHA = 0.11                               # the hairline round the picture
FONT_CANDIDATES = ("Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Helvetica Neue", "Inter", "Roboto", "Noto Sans", "Cantarell", "DejaVu Sans", "Arial")


def _rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex(r: float, g: float, b: float) -> str:
    return "#%02x%02x%02x" % (round(max(0, min(255, r))), round(max(0, min(255, g))), round(max(0, min(255, b))))


def mix(a: str, b: str, t: float) -> str:
    """The colour `t` of the way from `a` to `b` (0 = a, 1 = b), as '#rrggbb'."""
    (r1, g1, b1), (r2, g2, b2) = _rgb(a), _rgb(b)
    return _hex(r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t)


def with_alpha(h: str, alpha: float) -> tuple[int, int, int, int]:
    """(r, g, b, a) with a in 0..255, for painting."""
    r, g, b = _rgb(h)
    return r, g, b, round(max(0.0, min(1.0, alpha)) * 255)


def rgba_css(h: str, alpha: float) -> str:
    """A colour with transparency for a style sheet: 'rgba(r, g, b, a)'."""
    r, g, b, a = with_alpha(h, alpha)
    return f"rgba({r}, {g}, {b}, {a})"


def relative_luminance(h: str) -> float:
    def lin(c: int) -> float:
        c /= 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb(h)
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(a: str, b: str) -> float:
    """WCAG 2 contrast ratio of two '#rrggbb' colours (1 .. 21). Body text should reach 4.5, graphics and large text 3."""
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


@dataclass(frozen=True)
class Tokens:
    name: str
    dark: bool
    # surfaces, three steps: window (the gaps between panels), panel (the cards), raised (controls, menus, hover wells); sunken is the video and input wells
    window: str
    panel: str
    raised: str
    sunken: str
    titlebar: str
    border: str
    border_strong: str
    # text
    text: str
    text_dim: str
    text_faint: str
    # the accent (the logo's gaze ring orange) and its friends
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_text: str                                  # the accent as text or a thin line on a panel (darker in the light theme)
    on_accent: str                                    # text and icons ON an accent fill
    # data colours
    series: tuple
    lane_fixation: str
    lane_saccade: str
    lane_blink: str
    gaze_trail: str
    playhead: str
    video_bg: str
    # what is drawn ON the video (the picture is dark, white or anything: these are chosen to be seen on all of them, see the tests)
    video_ring: str                                   # the gaze ring
    video_ring_core: str                              # its centre dot
    video_trail: str                                  # the fading trail behind the ring
    video_text: str                                   # the frame and time readout
    video_text_bg: str                                # the box behind it (drawn with VIDEO_TEXT_BG_ALPHA)
    video_halo: str                                   # the dark halo under ring and trail (drawn with VIDEO_HALO_ALPHA)
    video_edge: str                                   # the hairline round the picture (drawn with VIDEO_EDGE_ALPHA)

    @property
    def hover(self) -> str:
        return mix(self.raised, self.text, 0.07)

    @property
    def pressed(self) -> str:
        return mix(self.raised, self.text, 0.14)

    @property
    def selection(self) -> str:
        """A soft accent wash for selected and checked things (text stays readable on it)."""
        return mix(self.panel, self.accent, 0.20 if self.dark else 0.16)

    @property
    def grid(self) -> str:
        return mix(self.panel, self.text, 0.09)


DARK = Tokens(
    name="dark", dark=True,
    window="#0c131f", panel="#131c2b", raised="#1c2840", sunken="#0a0f18", titlebar="#17223a",
    border="#223048", border_strong="#34476b",
    text="#e6edf7", text_dim="#a3b3ca", text_faint="#7285a1",
    accent="#ff7a2f", accent_hover="#ff8d4c", accent_pressed="#e8681e", accent_text="#ff9a4d", on_accent="#0b1220",
    series=("#3ccad6", "#a78bfa", "#5ad39b", "#f2c14e", "#f472b6", "#7aa2ff"),
    lane_fixation="#4cc9a0", lane_saccade="#f2b84b", lane_blink="#f27a9c",
    gaze_trail="#3ccad6", playhead="#ff8a3d", video_bg="#070b12",
    video_ring="#ff7a2f", video_ring_core="#fff1e0", video_trail="#3ccad6", video_text="#eaf0f8", video_text_bg="#080d16", video_halo="#000000", video_edge="#ffffff")

LIGHT = Tokens(
    name="light", dark=False,
    window="#e3e8f0", panel="#ffffff", raised="#f1f4f9", sunken="#e8edf4", titlebar="#f5f7fb",
    border="#d3dae5", border_strong="#aebacb",
    text="#162032", text_dim="#4d5b72", text_faint="#76849a",
    accent="#ff7a2f", accent_hover="#ff8d4c", accent_pressed="#e8681e", accent_text="#b13d08", on_accent="#0b1220",
    series=("#0b93a6", "#7557ec", "#1a935f", "#a86d00", "#cf3b7a", "#2f64d8"),
    lane_fixation="#1a935f", lane_saccade="#b37300", lane_blink="#cf3b7a",
    gaze_trail="#10a8b9", playhead="#e2560b", video_bg="#0b1220",
    video_ring="#ff7a2f", video_ring_core="#fff1e0", video_trail="#33d0e0", video_text="#eaf0f8", video_text_bg="#080d16", video_halo="#000000", video_edge="#ffffff")

_CURRENT: list = [DARK]


def tokens_for(name: str) -> Tokens:
    if name == "light":
        return LIGHT
    if name == "dark":
        return DARK
    raise ValueError(f"unknown theme {name!r}; use 'light' or 'dark'")


def current() -> Tokens:
    """The tokens that are in use now (custom painted widgets and icons read them while painting, so a theme change needs no rebuild)."""
    return _CURRENT[0]


def set_current(tokens: Tokens) -> None:
    _CURRENT[0] = tokens


def resolve(choice: str, system_is_dark: bool | None) -> str:
    """The theme to show for a choice ('light', 'dark' or 'system') when the system says dark (True), light (False) or does not say (None: light)."""
    if choice not in THEME_CHOICES:
        raise ValueError(f"unknown theme choice {choice!r}; use one of {THEME_CHOICES}")
    if choice == "system":
        return "dark" if system_is_dark else "light"
    return choice


def choose_font_family(available, system_family: str = "") -> str:
    """The font for the interface: the system's own UI font when it exists, else the first candidate that is installed, else the system's name."""
    names = {a.lower(): a for a in available}
    if system_family and system_family.lower() in names:
        return names[system_family.lower()]
    for cand in FONT_CANDIDATES:
        if cand.lower() in names:
            return names[cand.lower()]
    return system_family


# ---------------------------------------------------------------------------------------------------------------------------------- the style sheet
def build_stylesheet(t: Tokens) -> str:
    """The style sheet of the whole program for one set of tokens. Everything that Qt widgets draw themselves (buttons, tabs, menus, scroll bars, sliders,
    tool tips, splitters, dock frames) is here; custom painted widgets (video, timeline, check rows) read the same tokens while painting."""
    r, fs = RADIUS, FONT_PX
    s1, s2, s3, s4 = SPACING
    return f"""
/* GazeWake Qt spike - {t.name} theme. Generated by gazewake_qt/theme.py from the design tokens. */
* {{ font-size: {fs['body']}px; }}
QWidget {{ color: {t.text}; }}
QMainWindow, QDialog {{ background: {t.window}; }}
QMainWindow::separator {{ background: {t.window}; width: {s2 - 2}px; height: {s2 - 2}px; }}
QMainWindow::separator:hover {{ background: {t.accent}; }}
QSplitter::handle {{ background: {t.window}; }}
QSplitter::handle:hover {{ background: {t.accent}; }}
QToolTip {{ background: {t.raised}; color: {t.text}; border: 1px solid {t.border_strong}; padding: {s1}px {s2}px; font-size: {fs['small']}px; }}

QMenuBar {{ background: {t.window}; color: {t.text}; padding: {s1 - 2}px {s2}px; spacing: 2px; border: 0; }}
QMenuBar::item {{ background: transparent; padding: {s1 + 1}px {s2 + 2}px; border-radius: {r['m']}px; }}
QMenuBar::item:selected {{ background: {t.hover}; }}
QMenuBar::item:pressed {{ background: {t.pressed}; }}
QMenu {{ background: {t.raised}; color: {t.text}; border: 1px solid {t.border_strong}; padding: {s1 + 2}px; }}
QMenu::item {{ padding: {s1 + 2}px {s4 + s3}px {s1 + 2}px {s3 + s2}px; border-radius: {r['s']}px; background: transparent; }}
QMenu::item:selected {{ background: {t.selection}; color: {t.text}; }}
QMenu::item:disabled {{ color: {t.text_faint}; background: transparent; }}
QMenu::separator {{ height: 1px; background: {t.border}; margin: {s1}px {s2}px; }}
QMenu::icon {{ padding-left: {s2}px; }}

QToolBar {{ background: {t.window}; border: 0; spacing: {s1}px; padding: {s1}px {s2}px {s2}px {s2}px; }}
QToolBar::separator {{ background: {t.border}; width: 1px; margin: {s1 + 2}px {s2}px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: {r['m']}px; padding: {s1}px; color: {t.text}; }}
QToolButton:hover {{ background: {t.hover}; }}
QToolButton:pressed {{ background: {t.pressed}; }}
QToolButton:checked {{ background: {t.selection}; border: 1px solid {t.accent_text}; color: {t.text}; }}
QToolButton:disabled {{ color: {t.text_faint}; }}
QToolButton::menu-indicator {{ image: none; width: 0px; }}
QToolButton[chip="true"] {{ padding: {s1}px {s2 + 2}px; color: {t.text_dim}; font-size: {fs['small']}px; border-radius: {r['s']}px; }}
QToolButton[chip="true"]:hover {{ color: {t.text}; }}
QToolButton[chip="true"]:checked {{ background: {t.accent}; border: 1px solid {t.accent}; color: {t.on_accent}; }}
QToolButton[primary="true"] {{ background: {t.accent}; border: 1px solid {t.accent}; border-radius: 20px; padding: 0px; }}
QToolButton[primary="true"]:hover {{ background: {t.accent_hover}; border-color: {t.accent_hover}; }}
QToolButton[primary="true"]:pressed {{ background: {t.accent_pressed}; border-color: {t.accent_pressed}; }}
QToolButton[flat="true"] {{ padding: {s1 - 1}px; border-radius: {r['s']}px; }}
QPushButton {{ background: {t.raised}; color: {t.text}; border: 1px solid {t.border_strong}; border-radius: {r['m']}px; padding: {s1 + 2}px {s3 + 2}px; }}
QPushButton:hover {{ background: {t.hover}; }}
QPushButton:pressed {{ background: {t.pressed}; }}
QPushButton:disabled {{ color: {t.text_faint}; border-color: {t.border}; }}
QPushButton[primary="true"] {{ background: {t.accent}; border-color: {t.accent}; color: {t.on_accent}; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: {t.accent_hover}; border-color: {t.accent_hover}; }}
QPushButton[primary="true"]:pressed {{ background: {t.accent_pressed}; border-color: {t.accent_pressed}; }}

QFrame#Segmented {{ background: {t.sunken}; border: 1px solid {t.border}; border-radius: {r['m'] + 2}px; }}
QFrame#Segmented QToolButton {{ border-radius: {r['m']}px; }}

QScrollArea {{ background: transparent; border: 0; }}
QScrollBar:vertical {{ background: transparent; width: {s3 - 2}px; margin: 2px; border: 0; }}
QScrollBar:horizontal {{ background: transparent; height: {s3 - 2}px; margin: 2px; border: 0; }}
QScrollBar::handle:vertical {{ background: {t.border_strong}; border-radius: {s1 + 1}px; min-height: {s4 + s4}px; }}
QScrollBar::handle:horizontal {{ background: {t.border_strong}; border-radius: {s1 + 1}px; min-width: {s4 + s4}px; }}
QScrollBar::handle:hover {{ background: {t.text_faint}; }}
QScrollBar::handle:pressed {{ background: {t.text_dim}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0px; height: 0px; border: 0; background: transparent; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSlider::groove:horizontal {{ height: 4px; background: {t.border}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {t.accent}; border-radius: 2px; }}
QSlider::add-page:horizontal {{ background: {t.border}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {t.text}; border: 3px solid {t.panel}; width: 12px; height: 12px; margin: -8px 0; border-radius: 9px; }}
QSlider::handle:horizontal:hover {{ background: {t.accent_text if not t.dark else t.accent}; }}

QProgressBar {{ background: {t.sunken}; border: 1px solid {t.border}; border-radius: {r['m'] - 1}px; }}
QProgressBar::chunk {{ background: {t.accent}; border-radius: {r['s']}px; }}
QWidget#LoadWindow {{ background: {t.panel}; }}

QTabBar {{ background: transparent; qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {t.text_dim}; padding: {s1 + 2}px {s3}px; margin: 0 2px 0 0; border: 0; border-bottom: 2px solid transparent; font-size: {fs['small']}px; }}
QTabBar::tab:hover:!selected {{ color: {t.text}; background: {t.hover}; }}
QTabBar::tab:selected {{ color: {t.text}; border-bottom: 2px solid {t.accent}; }}
QMainWindow > QTabBar {{ background: {t.window}; }}

QStatusBar {{ background: {t.window}; color: {t.text_dim}; font-size: {fs['small']}px; border: 0; }}
QStatusBar::item {{ border: 0; }}
QStatusBar QLabel {{ color: {t.text_dim}; font-size: {fs['small']}px; }}

QDockWidget {{ border: 1px solid {t.border}; background: {t.panel}; }}
QDockWidget:floating {{ border: 1px solid {t.border_strong}; }}
QDockWidget > QWidget {{ background: {t.panel}; }}
QWidget#DockTitle {{ background: {t.titlebar}; border: 0; border-bottom: 1px solid {t.border}; }}
QWidget#DockTitle QLabel {{ background: transparent; color: {t.text}; font-size: {fs['small']}px; font-weight: 600; }}
QWidget#DockTitle QToolButton {{ padding: {s1 - 1}px; border-radius: {r['s']}px; }}
QWidget#DockBody, QWidget#PanelBody {{ background: {t.panel}; }}
QWidget#TransportBar {{ background: {t.panel}; }}
QLabel[role="caption"] {{ color: {t.text_dim}; font-size: {fs['caption']}px; background: transparent; }}
QLabel[role="readout"] {{ color: {t.text}; font-size: {fs['body']}px; background: transparent; }}
QLabel[role="title"] {{ color: {t.text}; font-size: {fs['title']}px; font-weight: 600; background: transparent; }}
QLabel[role="dim"] {{ color: {t.text_dim}; background: transparent; }}
"""


# ---------------------------------------------------------------------------------------------------------------------------------- the palette
def build_palette(t: Tokens):
    """A QPalette for the tokens (what no style sheet rule reaches: text cursors, item views, native dialogs). PySide6 is imported here."""
    from PySide6.QtGui import QColor, QPalette
    p = QPalette()
    c = QColor
    roles = {
        QPalette.ColorRole.Window: t.window, QPalette.ColorRole.WindowText: t.text, QPalette.ColorRole.Base: t.sunken, QPalette.ColorRole.AlternateBase: t.raised,
        QPalette.ColorRole.Text: t.text, QPalette.ColorRole.Button: t.raised, QPalette.ColorRole.ButtonText: t.text, QPalette.ColorRole.BrightText: t.text,
        QPalette.ColorRole.ToolTipBase: t.raised, QPalette.ColorRole.ToolTipText: t.text, QPalette.ColorRole.PlaceholderText: t.text_faint,
        QPalette.ColorRole.Highlight: t.accent, QPalette.ColorRole.HighlightedText: t.on_accent, QPalette.ColorRole.Link: t.accent_text,
        QPalette.ColorRole.LinkVisited: t.accent_text, QPalette.ColorRole.Light: t.raised, QPalette.ColorRole.Midlight: t.hover,
        QPalette.ColorRole.Mid: t.border, QPalette.ColorRole.Dark: t.border_strong, QPalette.ColorRole.Shadow: t.sunken,
        QPalette.ColorRole.Accent: t.accent,
    }
    for role, colour in roles.items():
        p.setColor(role, c(colour))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, c(t.text_faint))
    return p
