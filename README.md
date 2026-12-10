<div align="center">

<img src="assets/logo.svg" width="128" alt="GazeWake logo: a gaze ring leaving a curved, fading wake">

# GazeWake

**A free viewer for recorded walks: eye-tracker video with the gaze point, a map and your signals, on your own Windows PC.**

<a href="#install-and-start" title="Install GazeWake and open your recording"><img alt="Get started: install and run" height="56" src="https://img.shields.io/badge/Get%20started-Install%20and%20run-C8500F?style=for-the-badge&labelColor=21406B&logo=python&logoColor=white"></a>&nbsp;&nbsp;<a href="docs/USER_GUIDE.md" title="How to use GazeWake"><img alt="Documentation: the user guide" height="56" src="https://img.shields.io/badge/Documentation-User%20guide-12808B?style=for-the-badge&labelColor=21406B&logo=readthedocs&logoColor=white"></a>

<a href="../../issues/new/choose" title="Open an issue: the template asks for what a fix needs. Never attach a recording."><img alt="Report a problem" height="56" src="https://img.shields.io/badge/Report%20a-Problem-FFB066?style=for-the-badge&labelColor=21406B&logo=github&logoColor=white"></a>&nbsp;&nbsp;<a href="https://paypal.me/IvanCvetanovic" title="Optional: GazeWake is free"><img alt="Donate with PayPal (optional, GazeWake is free)" height="56" src="https://img.shields.io/badge/Donate%20with-PayPal-0070BA?style=for-the-badge&labelColor=21406B&logo=paypal&logoColor=white"></a>

[![Licence: MIT](https://img.shields.io/badge/licence-MIT-C8500F?labelColor=21406B)](LICENSE) ![Python 3.11 or newer](https://img.shields.io/badge/python-3.11%2B-12808B?labelColor=21406B&logo=python&logoColor=white) ![Windows 11](https://img.shields.io/badge/platform-Windows%2011-12808B?labelColor=21406B) ![Required dependencies: none, the Python standard library only](https://img.shields.io/badge/required%20dependencies-none%20%28standard%20library%29-12808B?labelColor=21406B)

</div>

GazeWake was built for a research group that records walks (eye tracker, wristband, phone GPS, air sensors) and is meant to be useful for similar studies. It is free and licensed under the [MIT licence](LICENSE).

<p align="center">
  <img src="assets/app-viewer.svg" width="900" alt="A drawing of the GazeWake viewer with no data in it: a side bar on the left; a bar along the top with the name of the recording and three buttons; the scene video with a circle for the gaze point and the map of a route next to it; the timeline with two signal lines, lanes for fixations, saccades, blinks, recording events and notes, and a red playhead; and the playback bar at the bottom. Numbers 1 to 6 mark the parts that are listed under How it looks.">
</p>

## Contents

- [How it looks](#how-it-looks)
- [What it gives you](#what-it-gives-you)
- [Install and start](#install-and-start)
- [Privacy in plain words](#privacy-in-plain-words)
- [Status](#status)
- [Documentation](#documentation)
- [Contributing and security](#contributing-and-security)
- [Support](#support)
- [Credits](#credits)
- [Licence](#licence)

## How it looks

The two pictures are drawings of GazeWake's own layout and colours, with no recording and no data in them.

**The viewer** (the picture at the top): the scene video with a circle where the person looked (1), the map of the walked route (2), the timeline with signals, eye-movement lanes and your own notes (3), the playback bar (4), the side bar with the signals to show (5) and the top bar with the buttons *About the alignment*, *Messages* and *Keyboard* (6).

**The analysis tools** (key M) open on the right: tabs for metrics, a gaze heat map, clock alignment, areas of interest, statistics, Clap and Survey (1), the stretch of the walk to look at (2) and its numbers (3). Close them with the cross or with M (4).

<p align="center">
  <img src="assets/app-analysis.svg" width="900" alt="A drawing of the GazeWake viewer with the analysis tools open and no data in them: the side bar is folded to a narrow strip, the bar along the top, the video, map, timeline and playback bar are narrower, and a panel called Analysis on the right shows a row of tabs, a list of stretches of the walk and a table of numbers. Numbers 1 to 4 mark the parts that are named in the text above it.">
</p>

## What it gives you

GazeWake puts what a walking study recorded onto one shared timeline:

- **Scene video with gaze.** The video of a Pupil Labs Neon eye tracker plays straight from its zip file (not unpacked), with a circle where the person looked.
- **Map and signals.** The walked route with a moving marker, and lines for signals you supply, such as heart rate or air temperature. These need a GPS track, a database or a signals file.
- **Eye-movement lanes and notes.** Fixations, saccades and blinks, and a lane for your own notes, which you can save as CSV files.
- **Numbers.** Metrics for the walk or any stretch you pick, a gaze heat map, areas of interest, statistics with tables for R, SPSS and Excel, and one page that compares all walks.
- **Clock alignment.** A hand-made time shift for each device.

Only the eye tracker's own streams (video, gaze, events) share one exact clock; other devices are lined up only roughly, and the viewer shows a note about this for each track. Four optional features (stimulus, live sensors, voice and face numbers) are off unless the owner of the PC switches them on; the [user guide](docs/USER_GUIDE.md) says how. GazeWake is not a replacement for the manufacturer's own software or for a commercial platform, and it does not claim the same numbers.

## Install and start

**Windows app, no Python needed.** Download `GazeWake-<version>-Setup.exe` from the [releases page](../../releases) (its SHA-256 is on the release page) and double-click it. It installs for you only, without administrator rights, with a Start-menu entry and a desktop shortcut; a small GazeWake window shows that it runs and has a Stop button. The installer is not signed with a certificate: Windows may show "Windows protected your PC" (*More info*, *Run anyway*), and Smart App Control or an application-control policy may refuse it with no way to override (other security software may also hold an unsigned installer for a few minutes). In that case use the zip below, which is also the way for the Live sensors and for face programs that need Python packages. What was tried: the file of the release was installed, started, closed and uninstalled once on the PC where it was built, with Smart App Control switched off for the test (49 automatic checks, none failed); with Smart App Control on, that PC had refused the file earlier, and it has not been tried on a second PC, on a PC with no Python at all, or as a copy downloaded with a browser. Details: [docs/WINDOWS_APP.md](docs/WINDOWS_APP.md).

**Zip, with your own Python:**

1. **Install Python 3.11 or newer** from python.org (tick "Add python.exe to PATH"). Nothing else is needed: GazeWake uses the Python standard library only.
2. **Get GazeWake.** Download `GazeWake-<version>.zip` from the [releases page](../../releases) and unzip it anywhere (the release page gives its SHA-256, so you can check it), or clone this repository. Then double-click **`Start_GazeWake.bat`** (or run `python run_gazewake.py`). A window opens and stays open while GazeWake runs, and your browser opens the viewer. GazeWake is not signed with a certificate, so Windows may warn about a file from the internet; compare the SHA-256, or read the files, which are plain text.
3. **Choose your recordings.** The first time, GazeWake asks for the folder with your recording zips and remembers it. Do not unpack the zips.

You need Windows 11 and a web browser (Microsoft Edge is the one that was tested). Without a GPS track, database or signals file you still get the video, the gaze and the eye-movement lanes. Useful options are `--data-root "FOLDER"` (the folder with the recordings), `--zip "FILE"` (one recording), `--choose-folder` and `--no-browser`; `--help` lists them all.

**Desktop app (experimental).** The folder `gazewake_qt` holds a second front end, a native window made with PySide6: video with the gaze, marks, a GPS map, wristband tracks and a window for a whole study folder. It is not in the release zip or in the installer. It runs only from a clone of this repository (`python -m gazewake_qt`), in a Python environment of its own with PySide6 installed (pinned for Python 3.14; steps in [gazewake_qt/README.txt](gazewake_qt/README.txt)), and it has been tried on one PC only. It reads a recording in place, but it also writes (for example it copies the files that a person adds to a study folder). *Privacy in plain words* and *Status* below are about the browser viewer; what the desktop app reads, writes and sends, and what was checked on what, is in [docs/DATA_POLICY.md](docs/DATA_POLICY.md) and in `gazewake_qt/README.txt`.

## Privacy in plain words

- **Local only.** The server listens on `127.0.0.1` only, every address contains a random secret that changes with each start, and nothing is uploaded. Your notes, time shifts, areas and answers are saved on your PC, by default in `%LOCALAPPDATA%\GazeWake`. Files that you download (CSV tables) can hold real times and heart rates: treat them as personal data.
- **What can leave the PC, only if you switch it on.** The map background is off until you switch it on; then your browser asks `tile.openstreetmap.org` for map pictures, so OpenStreetMap learns which area you look at. The optional Live part opens connections of its own to devices that the owner configured. A program that the owner installs for the optional Face part is separate from GazeWake, which cannot stop it from reading other files or using the network.
- **Recordings are personal data.** They show the faces of passers-by, positions and heart rates. **They must never enter this repository**: not in code, tests, issues, pull requests, screenshots or notes. Tests use made-up data only.
- **Consent is yours to settle.** GazeWake cannot check consent: the consent rules of your own study and the law that applies to you decide who may see or analyse a recording. See [docs/DATA_POLICY.md](docs/DATA_POLICY.md).

## Status

Everything was built and tested on made-up data and is not validated on real recordings. Nobody has checked on a real recording that the gaze marks sit on the right things, and the numbers were not compared with the manufacturer's own software. Do not rely on a number from GazeWake for a decision or a publication without checking it yourself. [docs/STATUS.md](docs/STATUS.md) lists each feature with what it was tested on and what it still needs.

## Documentation

- [User guide](docs/USER_GUIDE.md): how to use GazeWake, screen by screen (in the release zip).
- [Hand-over guide](docs/HAND_OVER.md): the first five minutes, and what has not been checked yet (in the release zip).
- [Data policy](docs/DATA_POLICY.md): what GazeWake reads and writes, and the rules for personal data (in the release zip).
- [Status](docs/STATUS.md), [architecture](docs/ARCHITECTURE.md), [roadmap](docs/ROADMAP.md) and [changelog](docs/CHANGELOG.md). Every document is listed in [docs/README.md](docs/README.md).

## Contributing and security

Read [CONTRIBUTING.md](CONTRIBUTING.md) first: test data must be made up, and you must never attach a recording or a screenshot of a real video to an issue or a pull request. After cloning, switch on the commit hook that blocks the obvious data mistakes with `git config core.hooksPath .githooks`; the tests run with `python -I -B -X utf8 tools/run_tests.py`. Security problems go through the process in [SECURITY.md](SECURITY.md), not through a public issue. Everyone taking part is asked to follow the [code of conduct](CODE_OF_CONDUCT.md).

## Support

GazeWake is free, has no ads and nothing in it is locked. If it saves you time and you would like to say thanks, a donation is welcome and entirely optional. It changes nothing about the program or the licence.

<div align="center">

<a href="https://paypal.me/IvanCvetanovic" title="Optional: GazeWake is free"><img alt="Donate with PayPal (optional, GazeWake is free)" height="56" src="https://img.shields.io/badge/Donate%20with-PayPal-0070BA?style=for-the-badge&labelColor=21406B&logo=paypal&logoColor=white"></a>

</div>

The *Sponsor* button on the repository page leads to the same address. Reports, questions and pull requests help just as much.

## Credits

[Leaflet](https://leafletjs.com) 1.9.4 (BSD-2-Clause) draws the map; it is copied into the repository, with its licence and hashes in [THIRD_PARTY.md](THIRD_PARTY.md). The optional map background shows pictures from OpenStreetMap, map data &copy; [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).

## Licence

MIT (see [LICENSE](LICENSE)): free to use, copy, change and share, with no warranty and no liability of the author. The licence covers the **program code**. Recordings, databases and anything derived from them are personal data and are **not** covered; [docs/DATA_POLICY.md](docs/DATA_POLICY.md) still applies to them.
