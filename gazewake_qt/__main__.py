"""Command line of the Qt prototype.

    python -m gazewake_qt                                              ask for the recording in a file dialog, then as below
    python -m gazewake_qt --zip RECORDING.zip                         open the window (a small window with a progress bar while the tables are read)
    python -m gazewake_qt --zip RECORDING.zip --selftest --out-dir D   headless self test: screenshots in D/shots, report in D/selftest.json, exit 0 or 1
                                                                       (2 for a file that cannot be used, and for a --settings file that is there already)
    python -m gazewake_qt --zip RECORDING.zip --player pyav            use the PyAV player (default: auto = Qt Multimedia, else PyAV)
    python -m gazewake_qt --study FOLDER                               open a study folder in the study window: its participants, their data sources and timelines

Run it with the virtual environment's Python from the repository folder (the folder that holds `gazewake` and `gazewake_qt`); use `python -B` to keep
`__pycache__` folders out of the repository. The environment variable GAZEWAKE_PLAYER (pyav, qtmm or auto) replaces "auto" (see player_factory.py).
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile


def ask_for_zip(folder: str = "") -> str:
    """The recording the person picks in a file dialog ("" when the dialog is closed), which starts in `folder`. Needs a running QApplication. A separate function so a
    test can replace it."""
    from PySide6.QtWidgets import QFileDialog
    path, _ = QFileDialog.getOpenFileName(None, "Open an eye-tracker export (the .zip file, not unpacked)", folder, "Exports (*.zip);;All files (*)")
    return path


def main(argv=None, *, on_started=None) -> int:
    """Returns the exit code: 0 after a normal run, 2 when the file cannot be used (the window that says why stays open until the person closes it) or no player can be made.
    With --study: 2 when the folder cannot be used and no other study folder was read before the program ended.
    With --selftest: 0 when every check passed, 1 when one failed, and 2 also when the file named with --settings is there already.
    `on_started(launcher)` (optional, for tests) is called once the loading has been started (with --study it is given the study window)."""
    ap = argparse.ArgumentParser(prog="python -m gazewake_qt", description="GazeWake Qt prototype (native window, docking, themes).")
    ap.add_argument("--zip", default=None, metavar="FILE", help="an eye-tracker export (.zip); without it a file dialog asks for one")
    ap.add_argument("--study", default=None, metavar="FOLDER", help="a study folder (day folders with one folder per participant) to open in the study window; the program writes its own files into the folder _gazewake in it, "
                    "and Add data copies new files into the study, but no data file that is there is changed or replaced. "
                    "Not together with --zip, --gpx, --db or --selftest; the clock times are those of the study's own settings (--tz is for --zip)")
    ap.add_argument("--theme", choices=("light", "dark", "system"), default=None, help="start with this theme (default: the saved choice, else 'system')")
    ap.add_argument("--player", choices=("auto", "pyav", "qtmm"), default="auto", help="the video player: qtmm (Qt Multimedia), pyav (PyAV) or auto (qtmm, else pyav)")
    ap.add_argument("--settings", metavar="FILE", default=None, help="the settings file for the saved layout and theme (default: one in the user's config folder). "
                    "With --selftest it must be a file that is not there yet, else the self test refuses (default there: its own file in --out-dir, made anew)")
    ap.add_argument("--db", default=None, metavar="FILE", help="the Urban Heat database (urban_heat.sqlite) with the wristband (heart rate, temperature), air sensor and weather columns; without it the one in a database/build folder above the recording is used, if there is one")
    ap.add_argument("--gpx", default=None, metavar="FILE", help="the phone's GPS route of the walk (a .gpx file) to show on the map; without it the map offers the one file of a gps folder next to the recording")
    ap.add_argument("--annotations-dir", default=None, metavar="FOLDER", help="the folder of the hand marks and saved time shifts (the browser viewer's annotations folder; default: %%LOCALAPPDATA%%\\GazeWake\\annotations)")
    from gazewake import server
    ap.add_argument("--tz", default=None, metavar="ZONE", help=f"time zone of the clock times in the marks' CSV file (default: {server.DEFAULT_TZ}, as in the browser viewer); "
                    "--tz UTC needs no time zone rules from the PC; a PC without them shows UTC and says so")
    ap.add_argument("--selftest", action="store_true",
                    help="run headless (offscreen), check the behaviour, save screenshots, exit 0 (all ok), 1, or 2 (it did not run)")
    ap.add_argument("--out-dir", metavar="FOLDER", default=None, help="selftest: where the screenshots (in 'shots') and selftest.json go (default: a folder in the system temp folder)")
    ap.add_argument("--screen", metavar="SIZE", default=None, help="selftest: the virtual screen the windows are fitted to, for example 2560x1440 or 1366x768@1.5 (physical size, then the scale; "
                    "default: GAZEWAKE_QT_SCREEN, else 2560x1440)")
    args = ap.parse_args(argv)
    if args.study is not None:
        if not args.study.strip():
            ap.error("--study needs a folder")
        others = [name for name, given in (("--zip", args.zip is not None), ("--gpx", args.gpx is not None), ("--db", args.db is not None), ("--selftest", args.selftest)) if given]
        if others:
            ap.error(f"--study cannot be used together with {', '.join(others)}")
    if args.selftest and not args.zip:
        ap.error("--selftest needs --zip FILE")
    if args.screen is not None:
        from .screens import parse_screen_spec
        if parse_screen_spec(args.screen) is None:
            ap.error(f"--screen {args.screen!r} is not a size like 2560x1440 or 1366x768@1.5")

    from . import appearance
    if args.selftest:
        appearance.prepare_offscreen()
    from gazewake import library, localpath
    from . import data, player_factory
    data.set_annotations_dir(args.annotations_dir)                  # the saved time shifts are looked for there (the marks use the same folder: see window.MainWindow)
    try:
        zone, zone_note = data.resolve_time_zone(args.tz)           # the browser viewer's default zone unless --tz says another; UTC and one sentence when the PC has no zone rules
    except data.TimeZoneProblem as e:
        print(f"--tz: {e}", file=sys.stderr)
        return 2
    try:
        player_factory.resolve_kind(args.player)                    # a player that cannot be made is said at once, before anything is read
    except (player_factory.PlayerUnavailable, ValueError) as e:
        print(f"{e}", file=sys.stderr)
        return 2
    if args.selftest:
        try:
            data.load(args.zip)                                     # a file that cannot be used (a zip on a network among them: nothing is asked of the disk) is said before anything is written
        except data.LoadError as e:
            print(f"This file cannot be used: {e}", file=sys.stderr)
            return 2
        from . import selftest
        out = args.out_dir or os.path.join(tempfile.gettempdir(), "gazewake_qt_selftest")
        return selftest.run(args.zip, out, settings_path=args.settings, player_kind=args.player, gpx_path=args.gpx, screen=args.screen)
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
    if args.study is not None:
        return open_study(app, tm, args, settings_path, on_started)
    zip_path = args.zip
    if not zip_path:
        from .ui_memory import UiMemory
        memory = UiMemory.for_path(settings_path)
        folder = memory.folder("recording")                         # where a recording was picked the last time
        zip_path = ask_for_zip(folder) if folder else ask_for_zip()
        if zip_path and not localpath.is_network_path(zip_path):   # (a zip on a network is refused by the loader below; its folder is never kept for the next start)
            memory.remember_folder("recording", zip_path)
    if not zip_path:
        return 0                                                    # the person closed the file dialog: nothing to open
    try:
        db_path = library.find_db(None, args.db) if args.db else data.find_database(zip_path)      # --db, else the database that lies above the recording (as the browser viewer finds it; none for a zip on a network: nothing is asked of its folders)
    except library.LibraryError as e:
        print(f"--db: {e}", file=sys.stderr)
        return 2
    launcher = Launcher(tm, zip_path, settings_path=settings_path, player_kind=args.player, marks_dir=args.annotations_dir,
                        annotations_dir=args.annotations_dir, tz=zone, tz_note=zone_note, db_path=db_path)             # the loader reads the saved shifts from the folder of the marks, and opens the session in the zone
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


def open_study(app, thememgr, args, settings_path, on_started=None) -> int:
    """`--study FOLDER`: the study window with that folder, until the program's last window is closed. The exit code (see `main`)."""
    from .study_window import StudyWindow
    window = StudyWindow(thememgr, settings_path=settings_path, player_kind=args.player, folder=os.path.abspath(args.study), annotations_dir=args.annotations_dir)
    seen = {"loaded": False, "failed": False}

    def failed(message: str) -> None:
        print(f"This study folder cannot be used: {message}", file=sys.stderr)          # (the window says it too, for a program started without a console)
        seen["failed"] = True

    window.studyFailed.connect(failed)
    window.studyLoaded.connect(lambda _info: seen.update(loaded=True))
    window.show()
    if on_started is not None:
        on_started(window)
    result = app.exec()
    if seen["failed"] and not seen["loaded"]:
        return 2
    return result


if __name__ == "__main__":
    sys.exit(main())
