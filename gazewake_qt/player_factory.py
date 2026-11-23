"""The one place that knows the two video players: `make_player(kind, rec)` returns a player for the scene video of a recording.

    kind "pyav"   the PyAV player (player.py + player_qt.py): needs the `av` package; the test oracle and the clip maker
    kind "qtmm"   the Qt Multimedia player (qt_player.py + qt_device.py): needs PySide6 with QtMultimedia and its FFmpeg plugin; the one that can ship
    kind "auto"   the first of `auto_order()` that is available: "pyav" on Windows, "qtmm" elsewhere. On Windows the Qt Multimedia player is NOT the default yet: its
                  `close()` never returns on the real Windows platform plugin (it does offscreen), so a window that uses it cannot be closed. Change `auto_order` back
                  when a test on the real platform shows that `close()` returns. The environment variable GAZEWAKE_PLAYER ("pyav", "qtmm" or "auto") replaces "auto"
                  (a developer's way to force a player for a whole run); an explicit "pyav" or "qtmm" argument always wins over the variable.

Both players have the same signals and methods (see gazewake_qt/README.txt). The window and the controller use only that surface: they never import a concrete
player. The Qt Multimedia player has more (`settled`, `released`, a warning text and a signal for a picture that cannot be shown); `optional_signal` and
`player_warning` let a caller use them when they are there and do without when they are not (no isinstance anywhere). The concrete modules are imported inside
`make_player`, so importing this one needs neither PyAV nor QtMultimedia.
"""
from __future__ import annotations

import os
import sys

__all__ = ["make_player", "resolve_kind", "auto_order", "available_kinds", "kind_of", "optional_signal", "player_warning", "PlayerUnavailable", "KINDS", "ENV_VAR",
           "UNAVAILABLE_SIGNAL_NAMES"]

KINDS = ("pyav", "qtmm", "auto")
ENV_VAR = "GAZEWAKE_PLAYER"
UNAVAILABLE_SIGNAL_NAMES = ("pictureUnavailable", "frameUnavailable", "unavailable")      # what a player may call its "this picture cannot be shown" signal


class PlayerUnavailable(Exception):
    """The wanted player cannot be made on this PC. The message is a plain sentence that says what is missing."""


def _pyav_problem() -> str | None:
    try:
        import av  # noqa: F401
    except ImportError:
        return "The PyAV player needs the 'av' package, which is not installed."
    return None


def _qtmm_problem() -> str | None:
    try:
        from PySide6 import QtMultimedia  # noqa: F401
        from PySide6.QtCore import QLibraryInfo
    except ImportError:
        return "The Qt Multimedia player needs PySide6 with QtMultimedia (the PySide6-Addons package), which is not installed."
    folder = os.path.join(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath), "multimedia")
    try:
        names = os.listdir(folder)
    except OSError:
        names = []
    if not any("ffmpeg" in n.lower() for n in names):
        return "Qt Multimedia has no FFmpeg plugin on this PC, so it cannot decode the scene video."
    return None


def available_kinds() -> dict:
    """{"pyav": None | reason, "qtmm": None | reason}: None when the player can be made, else a plain sentence about what is missing."""
    return {"pyav": _pyav_problem(), "qtmm": _qtmm_problem()}


def auto_order(platform: str | None = None) -> tuple:
    """The players "auto" tries, best first. Windows: PyAV first, because the Qt Multimedia player's `close()` hangs on the real Windows platform plugin (see the
    module text); every other platform: Qt Multimedia first (the one that can ship)."""
    return ("pyav", "qtmm") if (sys.platform if platform is None else platform) == "win32" else ("qtmm", "pyav")


def resolve_kind(kind: str = "auto", env: dict | None = None) -> str:
    """The concrete player ("pyav" or "qtmm") that `kind` means here. Raises ValueError for a name that is not one of KINDS and PlayerUnavailable when nothing fits."""
    if kind not in KINDS:
        raise ValueError(f"unknown player {kind!r}; use one of {KINDS}")
    if kind == "auto":
        forced = (os.environ if env is None else env).get(ENV_VAR, "").strip().lower()
        if forced:
            if forced not in KINDS:
                raise ValueError(f"{ENV_VAR} is {forced!r}; use one of {KINDS}")
            kind = forced
    if kind != "auto":
        problem = {"pyav": _pyav_problem, "qtmm": _qtmm_problem}[kind]()
        if problem:
            raise PlayerUnavailable(problem)
        return kind
    problems = available_kinds()
    for k in auto_order():
        if problems[k] is None:
            return k
    raise PlayerUnavailable(f"No video player can be made. {problems['qtmm']} {problems['pyav']}")


def make_player(kind: str = "auto", rec=None, parent=None, **options):
    """A player for the scene video of `rec` (a `data.Recording`). `options` go to the concrete player (the Qt Multimedia player takes `hardware_decoding`,
    `cache_bytes` ...; the PyAV player takes the options of `player.PlayerCore`). The player has an attribute `kind` ("pyav" or "qtmm")."""
    if rec is None:
        raise ValueError("make_player needs the recording")
    chosen = resolve_kind(kind)
    if chosen == "qtmm":
        from .qt_player import QtMultimediaPlayer
        p = QtMultimediaPlayer.from_recording(rec, parent, **options)
    else:
        from .player_qt import QtPlayer
        p = QtPlayer.from_recording(rec, parent, **options)
    p.kind = chosen
    return p


def kind_of(player) -> str:
    """"pyav" or "qtmm" for a player made here; "other" for any other object with the player's surface (a test double)."""
    return getattr(player, "kind", "other")


def optional_signal(player, *names):
    """The first signal of the player called one of `names`, or None (a player without it is fine: the caller then simply does not listen)."""
    for name in names:
        sig = getattr(player, name, None)
        if sig is not None and hasattr(sig, "connect"):
            return sig
    return None


def player_warning(player) -> str:
    """The plain-language warning a player holds (its `warning` property or attribute), "" when it has none or does not have the property."""
    w = getattr(player, "warning", "")
    return w if isinstance(w, str) else ""
