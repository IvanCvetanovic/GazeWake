"""`Start_GazeWake.bat --doctor`: a check of this PC in plain words, for a new PC or when something does not work.

Every line starts with OK, LOOK (worth a look, GazeWake can still work) or PROBLEM (GazeWake will not work until this is fixed) and says what to do. The report
never prints names of recordings, participants or folders (only counts and the length of a folder name), so that it can be sent to the person who
maintains the project. Nothing is changed on this PC except one tiny temporary file that is written and removed again in GazeWake's own notes folder.
Exit code: 0 = no PROBLEM, 1 = at least one PROBLEM.
"""
from __future__ import annotations

import os
import platform
import socket
import sys
from pathlib import Path
from typing import Callable

from . import __version__, annotations, library, localpath, timeutil

OK, LOOK, PROBLEM = "OK", "LOOK", "PROBLEM"
FIRST_PORT, PORT_TRIES = 8750, 50
WINDOWS_11_BUILD = 22000
BROWSERS = (
    ("Microsoft Edge", r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
    ("Microsoft Edge", r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
    ("Google Chrome", r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
    ("Google Chrome", r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
    ("Google Chrome", r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
)

Line = tuple[str, str, str, str]                                  # (what is checked, level, what was found, what to do or "")


def _python() -> Line:
    v = sys.version_info
    text = f"Python {v[0]}.{v[1]}.{v[2]}"
    if v < (3, 11):
        return ("Python", PROBLEM, f"{text} is too old.", "Install the newest Python from python.org (tick 'Add python.exe to PATH'), then start GazeWake again.")
    return ("Python", OK, text, "")


def _windows() -> Line:
    if os.name != "nt":
        return ("Windows", PROBLEM, "This is not Windows.", "GazeWake is made for Windows 11 only.")
    build = getattr(sys.getwindowsversion(), "build", 0)
    if build >= WINDOWS_11_BUILD:
        return ("Windows", OK, f"Windows 11 (build {build})", "")
    return ("Windows", LOOK, f"Windows version build {build} (older than Windows 11)", "GazeWake is made and tested for Windows 11. It may still work.")


def _time_zones() -> Line:
    try:
        timeutil.validate_tz("Europe/Vienna")
        off = timeutil.utc_offset_s(1_785_000_000 * 10 ** 9, "Europe/Vienna")
    except Exception as e:                                            # noqa: BLE001 - the report must never crash
        return ("Time zones", PROBLEM, "Windows' time-zone rules cannot be read.",
                f"Start GazeWake with --tz UTC (clock times are then shown in UTC), or update Windows. ({type(e).__name__})")
    return ("Time zones", OK, f"time-zone rules found (Vienna is UTC{off // 3600:+d} in this test)", "")


def _folder_window() -> Line:
    try:
        import tkinter  # noqa: F401
    except Exception:                                                  # noqa: BLE001
        return ("Folder window", LOOK, "The window for choosing a folder is not available in this Python.", "Start GazeWake with --data-root \"<folder>\" or drag the folder onto Start_GazeWake.bat.")
    return ("Folder window", OK, "available", "")


def _browser() -> Line:
    for name, template in BROWSERS:
        path = os.path.expandvars(template)
        if "%" not in path and os.path.isfile(path):
            return ("Browser", OK, f"{name} found", "")
    return ("Browser", LOOK, "Neither Microsoft Edge nor Google Chrome was found in the usual places.", "GazeWake opens your default browser; Microsoft Edge or Chrome is recommended (the viewer is tested with Edge).")


def _port() -> Line:
    for p in range(FIRST_PORT, FIRST_PORT + PORT_TRIES):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", p))
        except OSError:
            continue
        finally:
            s.close()
        return ("Network port", OK, f"port {p} is free" + ("" if p == FIRST_PORT else f" ({FIRST_PORT} is used by another program)"), "")
    return ("Network port", PROBLEM, f"No free port between {FIRST_PORT} and {FIRST_PORT + PORT_TRIES - 1}.", "Close other programs, or start GazeWake with --port <another number>.")


def _program_folder() -> Line:
    root = Path(__file__).resolve().parents[1]
    n = len(str(root))
    if n > 200:
        return ("Program folder", PROBLEM, f"The folder of GazeWake is too deep ({n} characters).", "Move the whole GazeWake folder closer to the drive root, for example to C:\\GazeWake.")
    if n > 150:
        return ("Program folder", LOOK, f"The folder of GazeWake is rather deep ({n} characters).", "If you ever see file errors, move the whole GazeWake folder closer to the drive root.")
    return ("Program folder", OK, f"{n} characters deep", "")


def _notes_folder() -> list[Line]:
    out: list[Line] = []
    try:
        folder = annotations.prepare_folder(annotations.default_folder())
    except Exception as e:                                             # noqa: BLE001
        msg = str(e) if isinstance(e, (annotations.StoreError, ValueError)) else type(e).__name__
        return [("Notes folder", PROBLEM, "GazeWake's folder for your notes cannot be used.", f"{msg}")]
    probe = Path(folder) / "gazewake_doctor.tmp"
    try:
        probe.write_bytes(b"x")
        probe.unlink()
        out.append(("Notes folder", OK, "can be written", ""))
    except OSError:
        out.append(("Notes folder", PROBLEM, "GazeWake cannot save notes in its folder.", "Check that the disk is not full and that you may write in your own user folder."))
        return out
    lock = annotations.InstanceLock(folder)
    try:
        free = lock.acquire()
        holder = lock.holder() if not free else {}
    finally:
        lock.release()
    if not free:
        where = f" (port {holder['port']}, since {holder['started']})" if holder.get("port") and holder.get("started") else ""
        out.append(("Running now", LOOK, f"Another GazeWake is running already{where}.", "Use that window, or close it before you start another one."))
    else:
        out.append(("Running now", OK, "no other GazeWake is running", ""))
    return out


def _data(root_override: str | None = None) -> list[Line]:
    from . import cli, urbanheat
    out: list[Line] = []
    root = root_override or cli.load_saved_root()
    if not root:
        return [("Data folder", LOOK, "No data folder has been chosen yet.", "The first time you start GazeWake it asks for the folder with the eye-tracker recordings.")]
    if localpath.is_network_path(root):
        return [("Data folder", PROBLEM, "The remembered data folder is on a network.", "Copy the recordings to a drive in this PC and start GazeWake with --choose-folder.")]
    if not os.path.isdir(root):
        return [("Data folder", PROBLEM, "The remembered data folder is not there any more (moved, or the drive is not connected).", "Connect the drive, or start GazeWake with --choose-folder.")]
    try:
        found = library.scan(root)
    except Exception as e:                                             # noqa: BLE001
        return [("Data folder", PROBLEM, "The data folder cannot be searched.", "The folder cannot be read (no permission, or the drive is not there). The exact message is not shown here because it names the folder." if isinstance(e, library.LibraryError) else type(e).__name__)]
    skipped = len(getattr(found, "skipped", []) or [])
    if not found:
        out.append(("Recordings", PROBLEM, "No eye-tracker export (zip file) was found in the data folder.",
                    "Choose the folder that contains the zip files (start with --choose-folder). Do not unpack the zips."))
    else:
        with_db = sum(1 for e in found if e.db_path)
        out.append(("Recordings", OK, f"{len(found)} recording{'s' if len(found) != 1 else ''} found" + (f" ({skipped} other zip file{'s' if skipped != 1 else ''} skipped)" if skipped else ""), ""))
    db = getattr(found, "db_path", None) or library.find_db(root, None)
    if not db:
        out.append(("Database", LOOK, "No Urban Heat database was found next to the data folder.", "Without it only the eye-tracker data show (no heart rate, air temperature ...). Give it with --db \"<file>\"."))
    else:
        try:
            d = urbanheat.UrbanHeatDb(db)
            extra = f", {len(d.warnings)} note{'s' if len(d.warnings) != 1 else ''}" if d.warnings else ""
            out.append(("Database", OK, f"found and readable{extra}", ""))
        except urbanheat.UrbanHeatError as e:
            out.append(("Database", PROBLEM, "The database was found but cannot be used.", str(e)))
        except Exception as e:                                         # noqa: BLE001
            out.append(("Database", PROBLEM, "The database was found but cannot be read.", type(e).__name__))
    return out


def checks(root: str | None = None) -> list[Line]:
    """All checks, each guarded: a check that fails itself becomes a LOOK line."""
    lines: list[Line] = []
    for name, fn in (("Python", _python), ("Windows", _windows), ("Time zones", _time_zones), ("Folder window", _folder_window), ("Browser", _browser),
                     ("Network port", _port), ("Program folder", _program_folder)):
        try:
            lines.append(fn())
        except Exception as e:                                         # noqa: BLE001
            lines.append((name, LOOK, f"could not be checked ({type(e).__name__})", ""))
    for name, fn in (("Notes folder", _notes_folder), ("Data folder", lambda: _data(root))):
        try:
            lines.extend(fn())
        except Exception as e:                                         # noqa: BLE001
            lines.append((name, LOOK, f"could not be checked ({type(e).__name__})", ""))
    return lines


def run(out: Callable[[str], None] = print, root: str | None = None) -> int:
    out(f"GazeWake {__version__} - check of this PC")
    out("(no names of recordings, people or folders are shown here, so you can send this report to the person who maintains GazeWake)")
    out("")
    lines = checks(root)
    width = max(len(w) for w, _, _, _ in lines)
    for what, level, found, todo in lines:
        out(f"  [{level:<7}] {what:<{width}}  {found}")
        if todo:
            out(f"  {'':9} {'':<{width}}  -> {todo}")
    problems = sum(1 for _, level, _, _ in lines if level == PROBLEM)
    looks = sum(1 for _, level, _, _ in lines if level == LOOK)
    out("")
    if problems:
        out(f"Result: {problems} problem{'s' if problems != 1 else ''} to fix before GazeWake can work" + (f", and {looks} thing{'s' if looks != 1 else ''} to look at." if looks else "."))
    elif looks:
        out(f"Result: GazeWake should work. {looks} thing{'s' if looks != 1 else ''} worth a look (see above).")
    else:
        out("Result: everything GazeWake needs is in place.")
    return 1 if problems else 0
