"""Command line of the Qt prototype.

    python -m gazewake_qt                                              ask for the recording in a file dialog, then as below
    python -m gazewake_qt --zip RECORDING.zip                         open the window (a small window with a progress bar while the tables are read)
    python -m gazewake_qt --zip RECORDING.zip --selftest --out-dir D   headless self test: screenshots in D/shots, report in D/selftest.json, exit 0 or 1
    python -m gazewake_qt --zip RECORDING.zip --player pyav            use the PyAV player (default: auto = Qt Multimedia, else PyAV)

Run it with the virtual environment's Python from the repository folder (the folder that holds `gazewake` and `gazewake_qt`); use `python -B` to keep
`__pycache__` folders out of the repository. The environment variable GAZEWAKE_PLAYER (pyav, qtmm or auto) replaces "auto" (see player_factory.py).
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile


def ask_for_zip() -> str:
    """The recording the person picks in a file dialog ("" when the dialog is closed). Needs a running QApplication. A separate function so a test can replace it."""
    from PySide6.QtWidgets import QFileDialog
    path, _ = QFileDialog.getOpenFileName(None, "Open an eye-tracker export (the .zip file, not unpacked)", "", "Exports (*.zip);;All files (*)")
    return path


def main(argv=None, *, on_started=None) -> int:
    """Returns the exit code: 0 after a normal run, 2 when the file cannot be used (the window that says why stays open until the person closes it) or no player can be made.
    `on_started(launcher)` (optional, for tests) is called once the loading has been started."""
    ap = argparse.ArgumentParser(prog="python -m gazewake_qt", description="GazeWake Qt prototype (native window, docking, themes).")
    ap.add_argument("--zip", default=None, metavar="FILE", help="an eye-tracker export (.zip); without it a file dialog asks for one")
    ap.add_argument("--theme", choices=("light", "dark", "system"), default=None, help="start with this theme (default: the saved choice, else 'system')")
    ap.add_argument("--player", choices=("auto", "pyav", "qtmm"), default="auto", help="the video player: qtmm (Qt Multimedia), pyav (PyAV) or auto (qtmm, else pyav)")
    ap.add_argument("--settings", metavar="FILE", default=None, help="the settings file for the saved layout and theme (default: one in the user's config folder)")
    ap.add_argument("--gpx", default=None, metavar="FILE", help="the phone's GPS route of the walk (a .gpx file) to show on the map; without it the map offers the one file of a gps folder next to the recording")
    ap.add_argument("--annotations-dir", default=None, metavar="FOLDER", help="the folder of the hand marks and saved time shifts (the browser viewer's annotations folder; default: %%LOCALAPPDATA%%\\GazeWake\\annotations)")
    ap.add_argument("--selftest", action="store_true", help="run headless (offscreen), check the behaviour, save screenshots, exit 0 (all ok) or 1")
    ap.add_argument("--out-dir", metavar="FOLDER", default=None, help="selftest: where the screenshots (in 'shots') and selftest.json go (default: a folder in the system temp folder)")
    args = ap.parse_args(argv)
    if args.selftest and not args.zip:
        ap.error("--selftest needs --zip FILE")

    from . import appearance
    if args.selftest:
        appearance.prepare_offscreen()
    from . import data, player_factory
    data.set_annotations_dir(args.annotations_dir)                  # the saved time shifts are looked for there (the marks use the same folder: see window.MainWindow)
    try:
        player_factory.resolve_kind(args.player)                    # a player that cannot be made is said at once, before anything is read
    except (player_factory.PlayerUnavailable, ValueError) as e:
        print(f"{e}", file=sys.stderr)
        return 2
    if args.selftest:
        try:
            data.load(args.zip)                                     # a file that cannot be used is said before anything is written
        except data.LoadError as e:
            print(f"This file cannot be used: {e}", file=sys.stderr)
            return 2
        from . import selftest
        out = args.out_dir or os.path.join(tempfile.gettempdir(), "gazewake_qt_selftest")
        return selftest.run(args.zip, out, settings_path=args.settings, player_kind=args.player, gpx_path=args.gpx)
    from PySide6.QtCore import QStandardPaths
    from .window import Launcher, LayoutSettings, resolve_theme_choice
    app = appearance.make_app(sys.argv[:1])
    settings_path = args.settings
    if not settings_path:
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation)
        os.makedirs(folder, exist_ok=True)
        settings_path = os.path.join(folder, "gazewake-qt-spike.ini")
    choice, _source = resolve_theme_choice(args.theme, LayoutSettings(settings_path))      # the command line, then the saved settings, then "system" (window.resolve_theme_choice)
    tm = appearance.ThemeManager(app, choice)
    zip_path = args.zip or ask_for_zip()
    if not zip_path:
        return 0                                                    # the person closed the file dialog: nothing to open
    launcher = Launcher(tm, zip_path, settings_path=settings_path, player_kind=args.player, marks_dir=args.annotations_dir)
    code = [0]

    def failed(message: str) -> None:
        print(f"This file cannot be used: {message}", file=sys.stderr)          # (a program started by a double click has no console: the window below says it)
        code[0] = 2                                                            # the window stays open with the message; closing it ends the program with this code

    launcher.failed.connect(failed)
    if args.gpx:                                                    # read once the window is up (the loader's worker has no GPS file): on a worker thread of its own
        launcher.ready.connect(lambda window: window.open_gpx(args.gpx))
    launcher.start()
    if on_started is not None:
        on_started(launcher)
    result = app.exec()
    return code[0] or result


if __name__ == "__main__":
    sys.exit(main())
