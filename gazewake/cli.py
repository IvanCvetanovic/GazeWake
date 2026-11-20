"""The command line of GazeWake (also what a double-click on Start_GazeWake.bat runs).

Without arguments: the first time, a folder window asks for the folder with the eye-tracker recordings and the choice is remembered in
%LOCALAPPDATA%\\GazeWake\\settings.json (or %GAZEWAKE_HOME%); later runs use it again. Then the program finds the recordings, starts the local
server (127.0.0.1 only, first free port from 8750 on), opens the browser and keeps running until the window is closed or Ctrl+C is pressed.
Every problem ends with a plain sentence that says what is wrong and what to do - never a traceback.

A folder or a zip file dragged onto Start_GazeWake.bat arrives as a bare argument and is understood (folder = --data-root, zip = --zip). Paths on a
network are refused before anything touches them (localpath.py). A second GazeWake on the same annotations folder is refused too (InstanceLock).
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import sys
import webbrowser
from pathlib import Path

from . import annotations, library, localpath, server, timeutil

DEFAULT_PORT = 8750
PORT_TRIES = 50
BUSY_PORT_ERRORS = (10048, 10013)                              # Windows: address already in use / not allowed to use this port
SETTINGS_NAME = "settings.json"


class CliError(Exception):
    """A problem the user can act on. The message is plain words; main() prints it and returns `code`."""

    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def say(text: str = "") -> None:
    print(text, flush=True)


def _port(text: str) -> int:
    try:
        n = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("the port must be a number") from None
    if not 0 <= n <= 65535:
        raise argparse.ArgumentTypeError("the port must be between 0 and 65535")
    return n


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="GazeWake", description="GazeWake shows recorded walks (eye-tracker video, map, sensor tracks) on one timeline, on this PC only.")
    ap.add_argument("--data-root", metavar="FOLDER", help="the folder with your eye-tracker recordings (zip files); GazeWake looks inside it, a few folders deep")
    ap.add_argument("--zip", action="append", default=[], metavar="FILE", help="one eye-tracker export (zip file); may be given several times")
    ap.add_argument("--db", metavar="FILE", help="the Urban Heat database (urban_heat.sqlite); found automatically next to the data folder if it is there")
    ap.add_argument("--gpx", metavar="FILE", help="a GPS track (.gpx) for the recording; used for every recording of this run, so give it with one recording")
    ap.add_argument("--signals", action="append", default=[], metavar="FILE",
                    help="a CSV file with extra signals (a header row, a time column and columns of numbers); may be given several times; used for every recording of this run")
    ap.add_argument("--signals-tz", metavar="ZONE", help="time zone for a signals file whose times have no zone (default: the --tz zone)")
    ap.add_argument("--annotations-dir", metavar="FOLDER", help="where your annotations are saved (default: GazeWake's folder in %%LOCALAPPDATA%%)")
    ap.add_argument("--tz", default=server.DEFAULT_TZ, metavar="ZONE", help="time zone for clock times (default: %(default)s); --tz UTC shows UTC if Windows cannot give GazeWake its time-zone rules")
    ap.add_argument("--port", type=_port, default=DEFAULT_PORT, metavar="NUMBER", help=f"first port to try (default: {DEFAULT_PORT}); the next ones are tried if it is busy")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser by itself")
    ap.add_argument("--choose-folder", action="store_true", help="ask for the data folder again (and remember the new choice)")
    ap.add_argument("--selftest", action="store_true", help="for developers: accept self-test results posted by the page and print them")
    ap.add_argument("paths", nargs="*", metavar="FOLDER_OR_ZIP", help="what you get by dragging a folder (with recordings) or a zip file (one recording) onto Start_GazeWake.bat")
    return ap.parse_intermixed_args(argv)


# ------------------------------------------------------------------------------------------------ checking what the user gave
def _require_local(path, what: str) -> None:
    """CliError (plain words) when `path` is on a network. Called before anything is done with the path: Windows would contact the other computer."""
    try:
        localpath.require_local(path, what)
    except localpath.NetworkPathError as e:
        raise CliError(str(e)) from None


def _check_time_zone(tz: str) -> None:
    try:
        timeutil.validate_tz(tz)
    except ValueError as e:                                      # TimeZoneError: plain words, names the zone
        raise CliError(str(e)) from None
    except Exception:                                            # the Windows time-zone service itself is not usable (a missing icu.dll or one of its functions)
        advice = "Update Windows." if tz.strip().upper() == "UTC" else "Start GazeWake with --tz UTC (clock times are then shown in UTC), or update Windows."
        raise CliError(f"GazeWake could not read the time-zone rules of Windows. {advice}") from None


def _drop_clean(arg: str) -> str:
    """A dragged drive root arrives as D:" (cmd turns the closing quote after the backslash into part of the text): give D:\\ back."""
    arg = arg.strip().rstrip('"').strip()
    return arg + os.sep if re.fullmatch(r"[A-Za-z]:", arg) else arg


def take_dropped_paths(args: argparse.Namespace) -> list[str]:
    """Understand the bare arguments (a folder or a zip file dragged onto the launcher): a folder is the data folder, a zip is one recording.
    Returns plain sentences that say what was understood. Raises CliError for anything else."""
    notes: list[str] = []
    for raw in args.paths:
        arg = _drop_clean(raw)
        _require_local(arg, "What you dropped on GazeWake")
        if os.path.isdir(arg):
            if args.data_root:
                raise CliError("GazeWake was given two folders with recordings. Give it one folder (or one --data-root).")
            args.data_root = arg
            notes.append("You gave GazeWake a folder, so it looks for recordings inside it (the same as --data-root).")
        elif os.path.isfile(arg) and arg.lower().endswith(".zip"):
            args.zip.append(arg)
            notes.append("You gave GazeWake a zip file, so it opens that one recording (the same as --zip).")
        else:
            what = "was not found" if not os.path.exists(arg) else "is neither a folder nor a zip file"
            raise CliError(f"GazeWake does not know what to do with this: {arg}\nIt {what}. Give GazeWake the folder with your eye-tracker recordings "
                           "or one recording (a .zip file). You can drag a folder or a zip file onto Start_GazeWake.bat.")
    args.paths = []
    return notes


def refuse_network_paths(args: argparse.Namespace) -> None:
    """Every path that was named on the command line, before any of them is opened."""
    for value, what in ((args.data_root, "The data folder"), (args.db, "The database file"), (args.gpx, "The GPS file"),
                        (args.annotations_dir, "The annotations folder"), *((z, "The zip file") for z in args.zip),
                        *((f, "The signals file") for f in args.signals)):
        if value:
            _require_local(value, what)


def attach_signals(entries: list[library.LibraryEntry], files: list[str]) -> list[library.LibraryEntry]:
    """The entries with the files of --signals added to the ones found next to each recording (a file is never listed twice)."""
    if not files:
        return entries
    given = [os.path.abspath(f) for f in files]
    out = []
    for e in entries:
        have = {os.path.normcase(os.path.realpath(p)) for p in e.signals}
        out.append(dataclasses.replace(e, signals=e.signals + tuple(f for f in given if os.path.normcase(os.path.realpath(f)) not in have)))
    return out


def _inside(path: str, folder: str) -> bool:
    try:
        a, b = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
        return os.path.commonpath([a, b]) == b
    except ValueError:                                           # another drive
        return False


NOT_THERE = "The annotations folder must not be inside {what}: GazeWake does not write there. Choose another folder with --annotations-dir."


def _database_beside(root: str | None) -> str | None:
    """The study database that library.scan would find by itself for the data folder `root` (or None). Never asks a network folder."""
    if not root or localpath.is_network_path(root):
        return None
    try:
        return library.find_db(root)
    except (library.LibraryError, OSError):
        return None


def refuse_notes_in_data_folder(args: argparse.Namespace, root: str | None = None, databases=()) -> None:
    """A notes folder that the user chose must not lie in a folder of the study's data: GazeWake does not write there (docs/DATA_POLICY.md). Those are the
    folder with the recordings (`root`, or --data-root, and the folder of every --zip), the folder of the study database (--db, the one that is found by
    itself next to the data folder, and `databases`: the ones library.scan found), the folder of the GPS file and the folder of every signals file."""
    if not args.annotations_dir:
        return
    where = os.path.dirname
    places = [(root or args.data_root, "the folder with your recordings")]
    places += [(where(os.path.abspath(z)), "the folder with your recordings") for z in args.zip]
    found = [args.db] if args.db else [_database_beside(root or args.data_root)]
    places += [(where(os.path.abspath(db)), "the folder of the Urban Heat database") for db in (*found, *databases) if db]
    if args.gpx:
        places.append((where(os.path.abspath(args.gpx)), "the folder of the GPS file"))
    places += [(where(os.path.abspath(f)), "the folder of a signals file") for f in args.signals]
    for place, what in places:
        if place and _inside(args.annotations_dir, place):
            raise CliError(NOT_THERE.format(what=what))


def _leave_no_trace(folder: Path, lock_file: Path | None, remove_folder: bool) -> None:
    """A refused notes folder: take back the lock file and the folder that were made for it a moment ago (a folder that has anything else in it stays)."""
    for remove, path in ((os.unlink, lock_file), (os.rmdir, folder if remove_folder else None)):
        if path is not None:
            try:
                remove(path)
            except OSError:
                pass


def already_running_text(info: dict) -> str:
    where = ", ".join(x for x in ((f"since {info['started']}" if "started" in info else ""), (f"port {info['port']}" if "port" in info else "")) if x)
    return (f"GazeWake is already running on this PC{f' ({where})' if where else ''}.\n"
            "Please use that GazeWake window and the browser tab it opened; the full address is shown in that black window.\n"
            "If you cannot find them, close the other black GazeWake window and start GazeWake again.")


# ------------------------------------------------------------------------------------------------ remembered folder
def settings_path() -> Path:
    return annotations.home_folder() / SETTINGS_NAME


def load_saved_root() -> str | None:
    try:
        d = json.loads(settings_path().read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, annotations.StoreError):
        return None
    root = d.get("data_root") if isinstance(d, dict) else None
    return root if isinstance(root, str) and root else None


def save_root(root: str) -> None:
    try:
        path = settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        annotations.atomic_write(path, json.dumps({"version": 1, "data_root": root}, ensure_ascii=False, indent=1).encode("utf-8"))
    except (OSError, annotations.StoreError):
        say("GazeWake could not remember this folder for next time. You will be asked again.")


def ask_for_folder() -> str | None:
    """The Windows folder window. Returns the chosen folder, or None if the window was closed without a choice."""
    try:
        import tkinter
        from tkinter import filedialog
    except ImportError:
        raise CliError("The folder window could not be opened on this PC. Start GazeWake with --data-root \"<folder>\" instead.") from None
    try:
        window = tkinter.Tk()
    except tkinter.TclError:
        raise CliError("The folder window could not be opened. Start GazeWake with --data-root \"<folder>\" instead.") from None
    try:
        window.withdraw()
        window.attributes("-topmost", True)
        return filedialog.askdirectory(parent=window, title="GazeWake: choose the folder with your eye-tracker recordings", mustexist=True) or None
    finally:
        window.destroy()


# ------------------------------------------------------------------------------------------------ finding the recordings
def _scan(root: str, db: str | None) -> library.ScanResult:
    try:
        return library.scan(root, db_path=db)
    except library.LibraryError as e:
        raise CliError(str(e)) from None


def find_entries(args: argparse.Namespace, picker) -> tuple[list[library.LibraryEntry], str | None, str | None]:
    """(recordings, folder to remember or None, a note about zip files that were left out or None). Raises CliError with a plain message."""
    entries: list[library.LibraryEntry] = []
    try:
        db = library.find_db(None, args.db) if args.db else None
    except library.LibraryError as e:
        raise CliError(str(e)) from None
    for z in args.zip:
        _require_local(z, "The zip file")
        if not os.path.isfile(z):
            raise CliError(f"The zip file was not found: {z}")
        problem = library.check_export_zip(z)
        if problem:
            raise CliError(f"This file {problem}: {z}")
        entries.append(library.make_entry(z, db_path=db))
    root, remember, skipped = args.data_root, None, []
    if not root and not args.zip:
        root = None if args.choose_folder else load_saved_root()
        if root and localpath.is_network_path(root):             # judged by its text: not even os.path.isdir may ask the other computer
            say(f"The data folder you chose before is on a network and cannot be used:\n  {root}\n{localpath.NETWORK_HELP}")
            root = None
        elif root and not os.path.isdir(root):
            say(f"The data folder you chose before is not available now:\n  {root}")
            root = None
        elif root:
            say(f"Using the data folder you chose before:\n  {root}\n"
                f"To choose another folder, start GazeWake with --choose-folder (or delete the file {settings_path()} and start again).")
        if not root:
            say("Please choose the folder with your eye-tracker recordings in the window that opens.")
            chosen = picker()
            if not chosen:
                raise CliError("No folder was chosen, so there is nothing to show. Start GazeWake again and choose the folder with the eye-tracker recordings.")
            _require_local(chosen, "The folder you chose")
            root = remember = os.path.normpath(chosen)
    args.resolved_root = root                                    # the data folder in use, whichever way it was named (the notes folder must not lie in it)
    if root:
        found = _scan(root, args.db)
        skipped = found.skipped
        known = {os.path.normcase(os.path.realpath(e.zip_path)) for e in entries}
        entries += [e for e in found if os.path.normcase(os.path.realpath(e.zip_path)) not in known]
        if not entries:
            lines = [f"No eye-tracker recordings were found in this folder:\n  {root}",
                     f"GazeWake looks for the zip files that the eye-tracker app saves as 'Timeseries Data + Scene Video' (up to {library.MAX_DEPTH} folders deep)."]
            lines += _skipped_lines(skipped)
            lines.append("Check that this is the right folder. To choose another one, start GazeWake with --choose-folder.")
            raise CliError("\n".join(lines))
    return entries, remember, "\n".join(_skipped_lines(skipped)) or None


def _skipped_lines(skipped: list[str]) -> list[str]:
    if not skipped:
        return []
    lines = [f"{len(skipped)} zip file(s) or folder(s) were left out:"] + [f"  {s}" for s in skipped[:5]]
    if len(skipped) > 5:
        lines.append(f"  ... and {len(skipped) - 5} more")
    return lines


# ------------------------------------------------------------------------------------------------ starting
def start_server(entries, args) -> server.GazeWakeServer:
    first = args.port
    tries = [0] if first == 0 else range(first, min(first + PORT_TRIES, 65536))
    for port in tries:
        try:
            srv = server.GazeWakeServer(entries, port=port, selftest=args.selftest, tz=args.tz, gpx_path=args.gpx, annotations_dir=args.annotations_dir,
                                        signals_tz=args.signals_tz)
        except annotations.StoreError as e:
            raise CliError(str(e)) from None
        except OSError as e:
            if getattr(e, "winerror", None) in BUSY_PORT_ERRORS:
                continue
            raise CliError(f"GazeWake could not open a network port on this PC ({e.strerror or e}). Is a firewall or security program blocking it?") from None
        if port != first:
            say(f"Port {first} is busy; using port {port} instead.")
        return srv
    raise CliError(f"No free port was found from {first} to {tries[-1]}. Close the other programs that use these ports, or start with --port <number>.")


def serve_until_stopped(srv: server.GazeWakeServer) -> None:
    srv.serve_forever(poll_interval=0.25)


def main(argv: list[str] | None = None, *, picker=ask_for_folder, browser=webbrowser.open, run=serve_until_stopped) -> int:
    """Returns the exit code. `picker`, `browser` and `run` can be replaced (tests): the folder window, the browser opener and the serving loop."""
    try:
        return _main(argv, picker, browser, run)
    except KeyboardInterrupt:                                   # Ctrl+C: the normal way to stop
        say("\nGazeWake stopped.")
        return 0


def _main(argv, picker, browser, run) -> int:
    lock = None
    try:
        try:
            args = parse_args(argv)
            _check_time_zone(args.tz)
            if args.signals_tz:
                _check_time_zone(args.signals_tz)
            hints = take_dropped_paths(args)
            refuse_network_paths(args)
            if args.annotations_dir:                             # before anything is created: the remembered folder counts too when no other source is named
                refuse_notes_in_data_folder(args, load_saved_root() if not (args.data_root or args.zip or args.choose_folder) else None)
            if args.gpx and not os.path.isfile(args.gpx):
                raise CliError(f"The GPX file was not found: {args.gpx}")
            for f in args.signals:
                if not os.path.isfile(f):
                    raise CliError(f"The signals file was not found: {f}")
            try:
                wanted_folder = Path(args.annotations_dir or annotations.default_folder())
                folder_was_there = wanted_folder.exists()
                notes_folder = annotations.prepare_folder(wanted_folder)
            except annotations.StoreError as e:
                raise CliError(str(e)) from None
            lock = annotations.InstanceLock(notes_folder)
            lock_was_there = lock.path.exists()
            if not lock.acquire():                               # two windows that both save notes would fight over the same files
                raise CliError(already_running_text(lock.holder()))
            for hint in hints:
                say(hint)
            entries, remember, skipped_note = find_entries(args, picker)
            entries = attach_signals(entries, args.signals)
            try:
                refuse_notes_in_data_folder(args, args.resolved_root, [e.db_path for e in entries])      # the folder was only now chosen (window) or the database only now found
            except CliError:
                lock.release()
                _leave_no_trace(notes_folder, None if lock_was_there else lock.path, not folder_was_there)
                raise
            srv = start_server(entries, args)
            lock.publish(srv.server_address[1])
        except CliError as e:
            print(f"\n{e}", file=sys.stderr, flush=True)
            return e.code
        try:
            if remember:
                save_root(remember)
            say(f"{len(entries)} recording{'s' if len(entries) != 1 else ''} found." + (" The Urban Heat database was found." if any(e.db_path for e in entries) else ""))
            if skipped_note:
                say(skipped_note)
            if args.gpx and len(entries) > 1:
                say("Note: the GPS track you gave is used for every recording.")
            if args.signals and len(entries) > 1:
                say("Note: the signals file" + ("s" if len(args.signals) > 1 else "") + " you gave " + ("are" if len(args.signals) > 1 else "is") + " used for every recording.")
            if args.selftest:
                srv.on_selftest = lambda result: say("SELFTEST_RESULT " + json.dumps(result, separators=(",", ":")))
            url = srv.url + (f"?rid={entries[0].rid}" if len(entries) == 1 else "")
            say(f"\nGazeWake is running at {srv.url}\nClose this window to stop GazeWake.\n")
            if not args.no_browser:
                try:
                    opened = browser(url)
                except Exception:                               # a browser that cannot be started must not stop the program
                    opened = False
                if not opened:
                    say("GazeWake could not open your browser by itself. Copy the address above into Edge or Chrome.")
            run(srv)
        finally:
            srv.server_close()
        say("GazeWake stopped.")
        return 0
    finally:
        if lock is not None:
            lock.release()
