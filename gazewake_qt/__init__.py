"""GazeWake Qt spike: a native desktop front end prototype (PySide6 + PyAV), kept apart from the stdlib-only `gazewake` package.

This package is NOT part of the release zip and nothing under gazewake/ imports it. The data layer (`data.py`) and the player core (`player.py`) are
free of Qt; only `player_qt.py` needs PySide6.

The window (run: `python -B -m gazewake_qt --zip FILE`, or `--selftest --out-dir FOLDER` headless): theme.py (design tokens, style sheet, palette, contrast; Qt-free
at import), scale.py (the timeline's numbers; Qt-free), icons.py (icons from SVG path strings), appearance.py (QApplication, theme switch at run time),
controller.py (one decoder and one clock for every view), video_view.py, timeline.py, panels.py (dock title bar, signals list, map placeholder, playback bar),
window.py (QMainWindow with QDockWidget panels, menus, keys, saved layout), selftest.py and __main__.py. Install the pinned packages of `requirements-qt.txt` into a virtual environment kept outside the repository.
"""

__all__: list[str] = []
