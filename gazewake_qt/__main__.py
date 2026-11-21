"""Command line of the Qt prototype.

    python -m gazewake_qt --zip RECORDING.zip                         open the window
    python -m gazewake_qt --zip RECORDING.zip --selftest --out-dir D   headless self test: screenshots in D/shots, report in D/selftest.json, exit 0 or 1

Run it with the virtual environment's Python from the repository folder (the folder that holds `gazewake` and `gazewake_qt`); use `python -B` to keep
`__pycache__` folders out of the repository.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gazewake_qt", description="GazeWake Qt prototype (native window, docking, themes).")
    ap.add_argument("--zip", required=True, metavar="FILE", help="an eye-tracker export (.zip)")
    ap.add_argument("--theme", choices=("light", "dark", "system"), default=None, help="start with this theme (default: the saved choice, else 'system')")
    ap.add_argument("--settings", metavar="FILE", default=None, help="the settings file for the saved layout and theme (default: one in the user's config folder)")
    ap.add_argument("--selftest", action="store_true", help="run headless (offscreen), check the behaviour, save screenshots, exit 0 (all ok) or 1")
    ap.add_argument("--out-dir", metavar="FOLDER", default=None, help="selftest: where the screenshots (in 'shots') and selftest.json go (default: a folder in the system temp folder)")
    args = ap.parse_args(argv)

    from . import appearance
    if args.selftest:
        appearance.prepare_offscreen()
    from . import data
    try:
        rec = data.load(args.zip)
    except data.LoadError as e:
        print(f"This file cannot be used: {e}", file=sys.stderr)
        return 2
    if args.selftest:
        from . import selftest
        out = args.out_dir or os.path.join(tempfile.gettempdir(), "gazewake_qt_selftest")
        return selftest.run(args.zip, out, settings_path=args.settings)
    from PySide6.QtCore import QStandardPaths
    from .window import LayoutSettings, MainWindow
    app = appearance.make_app(sys.argv[:1])
    settings_path = args.settings
    if not settings_path:
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation)
        os.makedirs(folder, exist_ok=True)
        settings_path = os.path.join(folder, "gazewake-qt-spike.ini")
    choice = args.theme or LayoutSettings(settings_path).theme_choice("system")
    tm = appearance.ThemeManager(app, choice)
    win = MainWindow(rec, tm, settings_path=settings_path)
    win.show()
    if win.settings is not None and win.settings.load_layout() is not None:
        win.restore_layout()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
