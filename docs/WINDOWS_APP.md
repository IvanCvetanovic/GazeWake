# GazeWake as a Windows app

GazeWake can be installed like any other Windows program: one installer file, a Start-menu entry and an optional desktop shortcut, no Python to install and no black window. It is the same program as the release zip, and it is still local: nothing is uploaded and the server listens on `127.0.0.1` only (the optional map background and the optional Live and Face parts are the only things that can reach further, and only when the owner of the PC switches them on; see the README).

This guide is installed with the app (in the `docs` folder of the program). It is for the person who installs GazeWake and for the IT staff who have to allow it. How the installer is built is in `CONTRIBUTING.md` and `docs/ARCHITECTURE.md` of the repository.

## What you get

- **One file**, `GazeWake-<version>-Setup.exe`, from the release page. It installs for **you only**: no administrator rights, no prompt of the user account control. It goes to the folder `GazeWake` inside the `Programs` folder in your `AppData\Local` folder (`%LOCALAPPDATA%\Programs\GazeWake`).
- **A Start-menu folder** `GazeWake` with three entries: *GazeWake*, *GazeWake - choose data folder* (asks for the folder with your recordings again) and *Uninstall GazeWake*. A **desktop shortcut** is offered and ticked; untick it if you do not want one.
- **Its own Python.** The installer carries the embeddable CPython of python.org (signed by the Python Software Foundation) together with the Tcl/Tk pieces that the small GazeWake window needs. It is private to GazeWake: it does not change the Python of the PC or the PATH, the only registry entry is the uninstall entry of the installer (for you only), and it has no `pip` and no packages. GazeWake still uses the Python standard library only.
- **The GazeWake program unchanged:** the same files as the release zip (viewer, analysis tools, guides). The installer holds no recordings, no personal data and no program of its own: it builds no `.exe`.
- **Licence texts** of everything that is bundled, in the `licenses` folder next to the program (`THIRD_PARTY.md` in the repository lists them).

## Install

1. Download `GazeWake-<version>-Setup.exe` from the project's releases page and, if you like, check it: the release page gives its SHA-256 (`certutil -hashfile GazeWake-<version>-Setup.exe SHA256`).
2. Double-click it. A short wizard asks only whether to put a shortcut on the desktop (ticked). At the end you can start GazeWake at once.
3. A small window called **GazeWake** opens and your browser shows the viewer. The first time, GazeWake asks for the folder with your recording zips and remembers it. Do not unpack the zips.

**The installer is not signed with a certificate.** Windows may show a blue *Windows protected your PC* window: choose *More info*, then *Run anyway*. On a PC with *Smart App Control* switched on, or with a policy that only allows signed programs, Windows may refuse to start the installer with no way to override it; GazeWake never asks you to switch such protection off. Other security software may also hold an unsigned installer for some minutes with no way to override it: wait, or use the zip route. Only a signed installer fixes this, and it does not exist yet. If your PC refuses it, use the zip route (see below).

## Start and stop

- Start GazeWake from the Start menu (*GazeWake*) or the desktop shortcut. **Where the user guide says `Start_GazeWake.bat`, use this item instead; where it speaks of the black window, read the small GazeWake window (closing it stops GazeWake); `--doctor` is the button *Check this PC*; `--choose-folder` is the Start-menu entry *GazeWake - choose data folder*.** To give the data folder directly, drag a folder (or one recording zip) onto the shortcut (this was not tried in the installed app; the same arguments work in the zip route, and the shortcut *GazeWake - choose data folder* asks for the folder). If GazeWake is already running, a second start only brings its window to the front and tells you that the folder you gave was not used: stop GazeWake first.
- The small **GazeWake** window shows that the program runs and has four buttons: *Open GazeWake*, *Open in my browser instead*, *Check this PC* and *Stop GazeWake*. Closing the window stops GazeWake, as the Stop button does. Starting GazeWake a second time brings the window that is already open to the front.
- The viewer opens in an Edge window without tabs and address bar (else Chrome, else your default browser). This window style is not a documented interface of the browser, and the presenter window, full screen and downloads were not tried in it: if something does not work, use *Open in my browser instead*, or set the environment variable `GAZEWAKE_BROWSER=default` to switch the special window off.
- In Task Manager and in the list of processes GazeWake appears as **Python** (`pythonw.exe`); the window and the taskbar icon say GazeWake.

## Where things are

- **Program:** `%LOCALAPPDATA%\Programs\GazeWake` (`python`, `app`, `licenses` and the icon). GazeWake never writes into it while it runs.
- **Your notes, time shifts, areas, answers and settings:** `%LOCALAPPDATA%\GazeWake`, exactly as with the zip route, so the two routes share them. They are **never** removed by an update or by the uninstaller. The zip route and the app cannot run at the same time (one lock on that folder).
- **Optional features** (stimulus, live sensors, voice, face numbers) are off unless you switch them on, as before: a file `features.txt` in the folder `%LOCALAPPDATA%\GazeWake`, written by the owner of the PC (see the user guide).

## What does not work in the app

The bundled Python is private and has no packages, so two things need the **zip route** with your own Python:

- the four **hardware adapters of the Live part** (they need the packages `pylsl`, `pupil_labs`, `serial` or `bleak`); the simulated source and the plain network line sources work;
- a **face program written in Python that needs packages**. Face programs that are `.exe` files are started as before; a Python program that needs only the standard library should also run (it is started with the private Python), but that was not tried.

The zip route stays available, and is the fallback for PCs that block installers. Both routes read the same recordings and keep the same notes.

## Updating and removing

- A newer `Setup.exe` installs over the old one (it removes the old `app` and `python` folders first and keeps your notes). Close GazeWake first; Setup asks you to if it is running.
- **Remove:** *Settings, Apps, Installed apps, GazeWake* (or the Start-menu entry *Uninstall GazeWake*). It removes the program and the shortcuts and leaves `%LOCALAPPDATA%\GazeWake` in place; delete that folder by hand if you do not want the notes.
- **If the uninstaller itself is blocked** (it is unsigned like the installer), remove by hand: delete the folder `%LOCALAPPDATA%\Programs\GazeWake`, the Start-menu folder `GazeWake` (Start menu, Programs), the desktop shortcut, and the registry key `HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Uninstall\GazeWake.Windows.App_is1`.
- If somebody installs with `/DIR="<folder>"` (IT scripts may), use a folder that is for GazeWake alone: Setup deletes the folders named `app` and `python` inside it before it installs.

## For IT: what to allow

| What | Value |
|---|---|
| Installer | `GazeWake-<version>-Setup.exe`, per user, no administrator rights; it is **not signed**: allow it by file hash (given on the release page) |
| Program | `python.exe` and `pythonw.exe` in the install folder, and its `.dll` and `.pyd` files: signed by the **Python Software Foundation** (the Microsoft runtime files by Microsoft). All files of the installed app with their SHA-256 are listed in `GazeWake-<version>-files.sha256.txt` on the release page, except `unins000.exe` and `unins000.dat`, which the installer writes at install time (the uninstaller is not signed) |
| Folder | `%LOCALAPPDATA%\Programs\GazeWake` (a path rule cannot trust a per-user folder: use the publisher or the hashes) |
| Network | none to the outside. The server listens on `http://127.0.0.1:<port>` only, with a secret in every address. The optional map background asks `tile.openstreetmap.org` only when a person switches it on |
| Browser | Microsoft Edge (or Chrome) in its app-window mode, started by GazeWake with the address of the local server |

## What was tested

Everything was built and tested on made-up data only (see `docs/STATUS.md` of the repository). The final `Setup.exe` of release 0.14.0, downloaded from the release page with the GitHub command-line tool, was installed silently into a folder whose name has a space and an accented letter, started the way its shortcut starts it, closed through its window and uninstalled on **one PC**, the one where it was made, with Smart App Control switched off for the test: all 49 checks of `tools/verify_windows_app.py` passed, none failed, and nothing was left behind (the notes folder is kept by design). With Smart App Control **on**, the same PC had refused this file on its one try earlier (it is new and unsigned; the build before it, which differed only in the text of one document, was refused in ten tries over about an hour), so a PC with Smart App Control on may refuse it outright; if yours does, use the zip route. On an earlier day the same protection had held back unsigned programs at their first start and let them through some minutes later, and on another PC it may refuse them outright. The viewer was seen once in the Edge window without tabs, in an earlier test; the 49 checks start the app with `--no-browser` and did not look at that window. It was **not** tried on a second PC, on a PC with no Python at all, as a copy downloaded with a browser (which carries the mark that makes Windows SmartScreen ask first) or with the wizard clicked by hand; in the Edge window the presenter window, full screen and downloads were not tried. `docs/STATUS.md` of the repository says exactly what ran.
