"""Where windows go: pure functions on rectangles and screen lists, with no Qt and no widget in sight, so every case (two screens side by side, one above the other,
a screen to the left of the primary one with negative coordinates, an unplugged screen, a screen of zero size, a saved rectangle bigger than the screen) can be tested
with plain numbers on any Python. `window.py` turns `QGuiApplication.screens()` into `ScreenInfo` objects and hands them to these functions.

Units are LOGICAL pixels (what Qt calls device-independent pixels: a screen of 1366 x 768 physical pixels at 150 % scaling is 911 x 512 here). A `Rect` that stands for a
window is its OUTER (frame) rectangle, title bar and borders included, unless a function says otherwise; the window turns it into its own geometry with the frame margins
it knows (`FRAME_FALLBACK` before the window has ever been shown).

    screen_for_rect(rect, screens)      the screen with the biggest overlap, else the primary one
    restore_rect(saved, screens, ...)   a saved rectangle put back on a current screen: the same size when it fits, inside the screen, never half outside
    fit_rect(rect, area)                the same size when it fits the area, else cut to it; moved inside
    other_screen(main, screens)         the screen a new video window goes to (not the one the main window is on)
    new_window_rect / floating_dock_rect   where a second video window and a floating panel go
    layout_class(available)             "standard" or "compact": which default layout the window opens with on this screen
    pick_first_valid(...)               the precedence "command line over saved settings over defaults"
"""
from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Rect", "ScreenInfo", "Margins", "FRAME_FALLBACK", "TITLE_BAR_H", "MIN_TITLE_VISIBLE_W", "STANDARD_MIN_W", "STANDARD_MIN_H", "STANDARD_VIDEO_COMFORT_H", "COMPACT_SIDE_MIN_W", "COMPACT_SIDE_MIN_H",
           "usable_screens", "primary_screen", "screen_for_rect", "screen_by_name", "title_bar_usable", "fit_rect", "restore_rect", "other_screen", "new_window_rect",
           "floating_dock_rect", "layout_class", "default_window_rect", "describe_screen", "pick_first_valid", "rect_from_text", "rect_to_text", "inflate", "deflate",
           "fits_inside", "union_area", "parse_screen_spec"]

TITLE_BAR_H = 32                  # the height of a window's title bar that must stay visible (the native one is about 31 logical pixels, a dock's own one 32)
MIN_TITLE_VISIBLE_W = 96          # of the title bar at least this much (or all of it, when the window is narrower) must be on a screen
STANDARD_MIN_W = 1200             # the three columns of the standard layout (signals list, video, map) are comfortable from this width; a narrower area gets the compact layout
STANDARD_MIN_H = 1000             # the standard layout's height need in logical pixels (task bar taken off) when the window has not measured it: a test pins it at or above the real need (about 980)
STANDARD_VIDEO_COMFORT_H = 260    # the standard layout is chosen only when the scene video gets at least this height (its own minimum is 160): a shorter area gets the compact layout
COMPACT_SIDE_MIN_W = 1050         # the compact layout keeps the signals list and the map as tabs at the left only when the area is at least this wide; else they are hidden
COMPACT_SIDE_MIN_H = 500          # ... and at least this high (the marks panel in those tabs needs about 490 pixels of window height); a shorter area hides them too


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    @property
    def is_empty(self) -> bool:
        return self.w <= 0 or self.h <= 0

    @property
    def area(self) -> int:
        return 0 if self.is_empty else self.w * self.h

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2.0, self.y + self.h / 2.0

    def intersect(self, other: "Rect") -> "Rect":
        x0, y0 = max(self.x, other.x), max(self.y, other.y)
        x1, y1 = min(self.right, other.right), min(self.bottom, other.bottom)
        return Rect(x0, y0, max(0, x1 - x0), max(0, y1 - y0))

    def overlap_area(self, other: "Rect") -> int:
        return self.intersect(other).area

    def contains(self, other: "Rect") -> bool:
        return (not other.is_empty and other.x >= self.x and other.y >= self.y and other.right <= self.right and other.bottom <= self.bottom)

    def contains_point(self, x: float, y: float) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom

    def translated(self, dx: int, dy: int) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.w, self.h)

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.w, self.h)


@dataclass(frozen=True)
class ScreenInfo:
    """One screen as the functions below see it: `geometry` is the whole screen, `available` the part that windows may use (the task bar taken off)."""
    name: str
    geometry: Rect
    available: Rect
    dpr: float = 1.0
    primary: bool = False


@dataclass(frozen=True)
class Margins:
    """The window frame around a window's client area: left, top (the title bar), right, bottom."""
    left: int = 0
    top: int = 0
    right: int = 0
    bottom: int = 0

    @property
    def width(self) -> int:
        return self.left + self.right

    @property
    def height(self) -> int:
        return self.top + self.bottom


FRAME_FALLBACK = Margins(8, 32, 8, 8)       # what a window's frame is taken to be before it was shown once (a Windows 10 / 11 frame at 100 %: 16 x 40 in all)


def inflate(geometry: Rect, margins: Margins) -> Rect:
    """The outer rectangle of a window from its client geometry."""
    return Rect(geometry.x - margins.left, geometry.y - margins.top, geometry.w + margins.width, geometry.h + margins.height)


def deflate(outer: Rect, margins: Margins) -> Rect:
    """The client geometry of a window from its outer rectangle."""
    return Rect(outer.x + margins.left, outer.y + margins.top, max(0, outer.w - margins.width), max(0, outer.h - margins.height))


# ------------------------------------------------------------------------------------------------------------------------------ the screen list
def usable_screens(screens) -> list[ScreenInfo]:
    """The screens that can hold a window: a screen with no size is dropped, and one whose available area is empty (a task bar that fills it: a broken report) is
    given its whole geometry as available area. The order is kept."""
    out: list[ScreenInfo] = []
    for s in screens or ():
        if s is None or s.geometry.is_empty:
            continue
        out.append(s if not s.available.is_empty else ScreenInfo(s.name, s.geometry, s.geometry, s.dpr, s.primary))
    return out


def primary_screen(screens) -> ScreenInfo | None:
    usable = usable_screens(screens)
    return next((s for s in usable if s.primary), usable[0] if usable else None)


def screen_by_name(screens, name: str) -> ScreenInfo | None:
    return next((s for s in usable_screens(screens) if name and s.name == name), None)


def screen_for_rect(rect: Rect, screens) -> ScreenInfo | None:
    """The screen that holds most of `rect` (the biggest overlap with its geometry); a rectangle that touches no screen, and an empty one that lies outside every screen,
    belongs to the primary screen; an empty rectangle inside a screen belongs to it. A tie is won by the primary screen, then by the earlier one in the list. None when
    there is no usable screen."""
    usable = usable_screens(screens)
    if not usable:
        return None
    primary = primary_screen(usable)
    if rect.is_empty:
        cx, cy = rect.x, rect.y
        return next((s for s in usable if s.geometry.contains_point(cx, cy)), primary)
    best, best_area = None, 0
    for s in usable:
        a = rect.overlap_area(s.geometry)
        if a > best_area or (a == best_area and a > 0 and s is primary and best is not primary):
            best, best_area = s, a
    return best or primary


def union_area(rect: Rect, screens) -> int:
    """How many pixels of `rect` lie on the available areas of the screens (the areas of two screens do not overlap on a real desktop; overlapping ones are counted once
    each, which only matters for broken reports)."""
    return sum(rect.overlap_area(s.available) for s in usable_screens(screens))


def title_bar_usable(rect: Rect, screens, title_h: int = TITLE_BAR_H, min_w: int = MIN_TITLE_VISIBLE_W) -> bool:
    """Can the person still grab the window by its title bar: the strip of `title_h` pixels at the top of `rect` is fully visible over at least `min_w` pixels (or its
    whole width, for a narrower window) on the available area of ONE screen."""
    if rect.is_empty:
        return False
    strip = Rect(rect.x, rect.y, rect.w, min(title_h, rect.h))
    need_w = min(min_w, strip.w)
    for s in usable_screens(screens):
        got = strip.intersect(s.available)
        if got.h >= strip.h and got.w >= need_w:
            return True
    return False


def fits_inside(rect: Rect, area: Rect) -> bool:
    return area.contains(rect)


# ------------------------------------------------------------------------------------------------------------------------------ fitting and restoring
def fit_rect(rect: Rect, area: Rect, min_size: tuple[int, int] = (0, 0)) -> Rect:
    """`rect` inside `area`: the size is kept when it fits, else cut to the area (never below `min_size` unless the area itself is smaller, which a window cannot help);
    the place is moved the least that is needed to be inside. An empty `area` returns `rect` unchanged."""
    if area.is_empty:
        return rect
    w = max(1, min(rect.w if rect.w > 0 else min_size[0] or area.w, area.w))
    h = max(1, min(rect.h if rect.h > 0 else min_size[1] or area.h, area.h))
    w, h = max(w, min(min_size[0], area.w)), max(h, min(min_size[1], area.h))
    x = min(max(rect.x, area.x), area.right - w)
    y = min(max(rect.y, area.y), area.bottom - h)
    return Rect(x, y, w, h)


def restore_rect(saved: Rect, screens, *, saved_screen: str = "", saved_screen_geometry: Rect | None = None, min_size: tuple[int, int] = (0, 0)) -> tuple[Rect, ScreenInfo | None]:
    """Put a rectangle that was saved earlier back on the screens that exist NOW. Returns (rectangle, the screen it is on); the screen is None when there is no usable
    screen at all (then the rectangle is returned as it was).

    1. When the screen it was on is still there (same name), the rectangle keeps its place on THAT screen, even if the screens were arranged differently meanwhile
       (it is moved by the difference of the two screens' corners: a window at 40 pixels from the left edge of the second monitor stays there).
    2. Else the screen with the biggest overlap holds it; one that touches no screen at all (the monitor it stood on was unplugged) goes to the primary screen.
    3. On that screen it is cut to the available area when it is bigger (a resolution that became smaller) and moved inside it: the result is never half outside a screen,
       so its title bar can always be grabbed (`title_bar_usable` holds for the result, tested). A window that spans two screens goes to the one that holds most of it."""
    usable = usable_screens(screens)
    if not usable:
        return saved, None
    target = screen_by_name(usable, saved_screen) if saved_screen else None
    rect = saved
    if target is not None and saved_screen_geometry is not None and not saved_screen_geometry.is_empty:
        rect = saved.translated(target.geometry.x - saved_screen_geometry.x, target.geometry.y - saved_screen_geometry.y)
    else:
        target = screen_for_rect(saved, usable)
        if saved.is_empty or saved.overlap_area(target.geometry) == 0:                 # its screen is gone: it comes to the middle of the primary screen's area at its size
            target = primary_screen(usable)
            rect = fit_rect(Rect(target.available.x + (target.available.w - max(saved.w, 1)) // 2, target.available.y + (target.available.h - max(saved.h, 1)) // 3,
                                 saved.w, saved.h), target.available, min_size)
    return fit_rect(rect, target.available, min_size), target


def other_screen(main: Rect, screens) -> ScreenInfo | None:
    """The screen a NEW video window goes to: any screen but the one the main window is on, the nearest one first (distance between the centres), the bigger one when two
    are equally near. None when there is only one usable screen (or none)."""
    usable = usable_screens(screens)
    here = screen_for_rect(main, usable)
    others = [s for s in usable if s is not here and s != here]
    if not others:
        return None
    mx, my = (here.geometry.center if here is not None else main.center)
    return min(others, key=lambda s: ((s.geometry.center[0] - mx) ** 2 + (s.geometry.center[1] - my) ** 2, -s.available.area))


def _near_main(size: tuple[int, int], main: Rect, area: Rect, index: int) -> Rect:
    step = 36 * (index % 6)
    return fit_rect(Rect(main.x + 60 + step, main.y + 80 + step, size[0], size[1]), area)


def new_window_rect(size: tuple[int, int], main: Rect, screens, index: int = 0) -> tuple[Rect, ScreenInfo | None]:
    """Where the `index`-th (0 based) additional video window goes: with more than one screen, centred on the screen the main window is NOT on (each further window
    36 pixels down and to the right of the one before, at most 6 steps); with one screen, near the main window, inside the screen. Returns (outer rectangle, screen)."""
    usable = usable_screens(screens)
    if not usable:
        return Rect(main.x + 60, main.y + 80, size[0], size[1]), None
    other = other_screen(main, usable)
    if other is None:
        here = screen_for_rect(main, usable)
        return _near_main(size, main, here.available, index), here
    a = other.available
    w, h = min(size[0], a.w), min(size[1], a.h)
    step = 36 * (index % 6)
    return fit_rect(Rect(a.x + (a.w - w) // 2 + step, a.y + (a.h - h) // 2 + step, w, h), a), other


def floating_dock_rect(size: tuple[int, int], main: Rect, screens, index: int = 0) -> tuple[Rect, ScreenInfo | None]:
    """Where a panel that is floated for the first time goes: next to the main window on its own screen when there is one screen; on the other screen (centred) when
    there are two or more. The same rule as a new video window, with its own size."""
    return new_window_rect(size, main, screens, index)


# ------------------------------------------------------------------------------------------------------------------------------ the default layout and size
def layout_class(available: Rect, need: tuple[int, int] | None = None) -> str:
    """"standard" (the panels in a row over the timeline and the playback bar) when the available area of the screen is at least `need` = (width, height) logical pixels,
    else "compact" (the video and the timeline side by side, one slim playback bar under them, no tool bar). An empty area counts as compact. `need` is what the standard
    layout really needs on this window (`MainWindow.standard_need`: its minimum size with the rows of the timeline, and a comfortable video); without it STANDARD_MIN_W x
    STANDARD_MIN_H stand in for it."""
    if available.is_empty:
        return "compact"
    need_w, need_h = need if need is not None else (STANDARD_MIN_W, STANDARD_MIN_H)
    return "standard" if available.w >= need_w and available.h >= need_h else "compact"


def default_window_rect(base: tuple[int, int], available: Rect, margins: Margins = FRAME_FALLBACK) -> Rect:
    """The CLIENT geometry the window opens with on a screen whose available area is `available`: `base` (the size for a big screen) when it fits with the frame,
    else the whole area less the frame; centred in the area (a window that fills the height sits at its top)."""
    max_w, max_h = max(1, available.w - margins.width), max(1, available.h - margins.height)
    w, h = min(base[0], max_w), min(base[1], max_h)
    x = available.x + margins.left + max(0, (max_w - w) // 2)
    y = available.y + margins.top + (0 if h >= max_h else max(0, (max_h - h) // 2))
    return Rect(x, y, w, h)


# ------------------------------------------------------------------------------------------------------------------------------ small helpers
def describe_screen(info: ScreenInfo, index: int, n: int) -> str:
    """The text of a "Move to screen" menu entry, for example "Screen 2 - 1920 x 1080 (\\\\.\\DISPLAY2)"; the primary one says so."""
    g = info.geometry
    tag = " (main screen)" if info.primary and n > 1 else ""
    name = f"  [{info.name}]" if info.name else ""
    return f"Screen {index + 1}{tag} - {g.w} x {g.h}{name}"


def pick_first_valid(candidates, valid=None, default=None):
    """The precedence rule in one place: `candidates` is a list of (source, value) from the strongest to the weakest (command line, then saved settings, then the
    built-in default). Returns (value, source) of the first value that is not None / "" and, when `valid` is given, is in it; (default, "default") when none is."""
    for source, value in candidates:
        if value is None or value == "":
            continue
        if valid is not None and value not in valid:
            continue
        return value, source
    return default, "default"


def rect_to_text(r: Rect) -> str:
    """"x y w h" (with spaces: an INI file splits a value at commas)."""
    return f"{r.x} {r.y} {r.w} {r.h}"


def rect_from_text(text) -> Rect | None:
    """A Rect from "x y w h" (as `rect_to_text` writes it), from "x,y,w,h", or from a list of four numbers (what an INI reader makes of a value with commas). None for
    anything else (a settings file can hold anything); a size of 0 or less, a number that is not finite and a huge number are refused."""
    try:
        if isinstance(text, (list, tuple)):
            parts = [float(p) for p in text]
        else:
            parts = [float(p) for p in str(text).replace(";", " ").replace(",", " ").split()]
    except (TypeError, ValueError):
        return None
    if len(parts) != 4 or any(p != p or abs(p) > 1_000_000 for p in parts) or parts[2] <= 0 or parts[3] <= 0:
        return None
    return Rect(*(int(p) for p in parts))


def parse_screen_spec(spec, taskbar: int = 40) -> list[ScreenInfo] | None:
    """A virtual screen from a text like "2560x1440" or "1366x768@1.5" (physical pixels, then the scale), for headless runs where the platform's own screen is a
    fixed 800 x 800 that means nothing: ONE screen, the primary one, at the origin, whose available area is `taskbar` logical pixels less high. None when the text is not
    such a size. The sizes in the result are logical pixels (the physical size divided by the scale)."""
    import re
    m = re.fullmatch(r"\s*(\d{3,5})\s*[xX]\s*(\d{3,5})\s*(?:@\s*([0-9]+(?:\.[0-9]+)?))?\s*", str(spec or ""))
    if not m:
        return None
    scale = float(m.group(3)) if m.group(3) else 1.0
    if not 0.5 <= scale <= 8.0:
        return None
    w, h = int(round(int(m.group(1)) / scale)), int(round(int(m.group(2)) / scale))
    geo = Rect(0, 0, w, h)
    return [ScreenInfo("virtual", geo, Rect(0, 0, w, max(1, h - taskbar)), scale, True)]
